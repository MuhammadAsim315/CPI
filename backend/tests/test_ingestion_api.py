"""End-to-end: API -> job queue -> worker -> pipeline -> DB + Qdrant.

Covers UC-03 (main + alternate flow), FR-07..FR-12, SR-05/07/08/09 and the
Qdrant permission payload that Module (iii) filters on (FR-14/SR-01).
"""

from __future__ import annotations

from typing import Any

import httpx
from qdrant_client import models
from sqlalchemy import func, select

from app.container import Container
from app.core.security import Principal
from app.db.session import get_sessionmaker
from app.models import AuditLog, Chunk, DomainEvent, IngestionJob
from app.services.permissions import qdrant_permission_filter
from app.worker import IngestionWorker
from tests.conftest import Tenant, drain
from tests.pdf_factory import Section, build_pdf, build_scanned_pdf, leave_policy_sections

API = "/api/v1/documents"


async def upload(
    client: httpx.AsyncClient, headers: dict[str, str], pdf: bytes, *, roles: list[int], **meta: Any
) -> httpx.Response:
    data: dict[str, Any] = {"title": "Leave Policy", "classification": "internal", **meta}
    data["allowed_role_ids"] = ",".join(map(str, roles))
    data = {k: str(v) for k, v in data.items() if v is not None}
    return await client.post(API, headers=headers, data=data, files={"file": ("leave.pdf", pdf, "application/pdf")})


async def points(container: Container, document_id: int | None = None) -> list[models.Record]:
    flt = (
        models.Filter(must=[models.FieldCondition(key="document_id", match=models.MatchValue(value=document_id))])
        if document_id
        else None
    )
    recs, _ = await container.vector_store.client.scroll(
        container.vector_store.collection, scroll_filter=flt, with_payload=True, limit=10_000
    )
    return recs


async def visible_docs(container: Container, principal: Principal, query: str = "leave days policy") -> set[int]:
    vec = container.embedder.embed([query])[0]
    res = await container.vector_store.client.query_points(
        container.vector_store.collection,
        query=vec,
        using="dense",
        query_filter=qdrant_permission_filter(principal),
        limit=100,
        with_payload=True,
    )
    return {p.payload["document_id"] for p in res.points}


def principal(t: Tenant, who: str) -> Principal:
    return {
        "engineer": Principal(t.engineer_id, t.company_id, t.role_employee, t.dept_eng, 1, False),
        "hrmgr": Principal(t.hr_manager_id, t.company_id, t.role_manager, t.dept_hr, 2, False),
        "admin": Principal(t.admin_id, t.company_id, t.role_hr, t.dept_hr, 3, True),
        "other": Principal(t.other_admin_id, t.other_company_id, t.other_role, None, 3, True),
    }[who]


# ======================================================================= UC-03
async def test_upload_ingest_index_main_flow(client, container, tenant, token_for, worker) -> None:  # type: ignore[no-untyped-def]
    admin = token_for(tenant.admin_id)
    r = await upload(client, admin, build_pdf(leave_policy_sections()), roles=[tenant.role_employee],
                     effective_date="2025-07-01")
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["ingestion_status"] == "uploaded" and r.headers["Location"] == body["status_url"]

    assert await drain(worker) == 1
    v = (await client.get(body["status_url"], headers=admin)).json()
    assert v["ingestion_status"] == "indexed", v
    assert v["stats"]["chunks"] >= 4 and v["stats"]["embedded"] == v["stats"]["chunks"]
    assert v["stats"]["pii_total"] >= 3  # name, email, phone, CNIC
    assert set(v["stage_timings"]) == {"parse", "redact", "chunk", "embed_index", "activate", "total"}

    doc_id = body["document_id"]
    doc = (await client.get(f"{API}/{doc_id}", headers=admin)).json()
    assert doc["current_version"] == 1 and doc["classification_label"] == "internal"

    # --- FR-10: metadata on every chunk, PostgreSQL and Qdrant agree
    chunks = (await client.get(f"{body['status_url']}/chunks", headers=admin)).json()
    assert chunks["total"] == v["stats"]["chunks"]
    pts = await points(container, doc_id)
    assert len(pts) == chunks["total"]
    assert {c["vector_ref"] for c in chunks["items"]} == {str(p.id) for p in pts}
    for p in pts:
        assert p.payload["is_active"] is True
        assert p.payload["allowed_roles"] == [tenant.role_employee]
        assert p.payload["classification"] == 1 and p.payload["company_wide"] is True
        assert p.payload["company_id"] == str(tenant.company_id)
        assert p.payload["effective_date"] == "2025-07-01"

    # --- SR-05: no PII anywhere downstream (DB chunks, vector payload, redacted text)
    content = (await client.get(f"{API}/{doc_id}/content", headers=admin)).json()["text"]
    everything = content + " ".join(c["text"] for c in chunks["items"]) + " ".join(p.payload["text"] for p in pts)
    for pii in ("Ayesha", "ayesha.khan@", "1234567", "35202"):
        assert pii not in everything
    assert "20 working days" in content  # policy facts preserved

    # --- SR-09 audit + outbox event for Module (iv) conflict detection
    async with get_sessionmaker()() as s:
        actions = set((await s.execute(select(AuditLog.action))).scalars())
        assert {"document.uploaded", "document.indexed"} <= actions
        events = (await s.execute(select(DomainEvent))).scalars().all()
        assert [e.event_type for e in events] == ["document.version.indexed"]
        assert events[0].payload["document_id"] == doc_id


async def test_new_version_incremental_reindex(client, container, tenant, token_for, worker) -> None:  # type: ignore[no-untyped-def]
    """UC-03 alternate flow / FR-12 / PR-02: only changed chunks are re-embedded."""
    admin = token_for(tenant.admin_id)
    r = await upload(client, admin, build_pdf(leave_policy_sections(annual_days=20)), roles=[tenant.role_employee])
    doc_id = r.json()["document_id"]
    await drain(worker)
    v1_points = {str(p.id) for p in await points(container, doc_id)}

    # v2: annual leave 20 -> 25 days and one new section
    r2 = await client.post(
        f"{API}/{doc_id}/versions",
        headers=admin,
        data={"change_note": "Annual leave increased to 25 days", "effective_date": "2026-01-01"},
        files={"file": ("leave-v2.pdf", build_pdf(leave_policy_sections(annual_days=25, extra_section=True)), "application/pdf")},
    )
    assert r2.status_code == 202, r2.text
    assert r2.json()["version_no"] == 2
    await drain(worker)

    v2 = (await client.get(f"{API}/{doc_id}/versions/2", headers=admin)).json()
    st = v2["stats"]
    assert v2["ingestion_status"] == "indexed"
    assert st["reused"] >= 2, st  # unchanged sections kept their vectors
    assert 1 <= st["embedded"] < st["chunks"], st  # only changed/new chunks embedded
    assert st["deleted"] >= 1  # the old "20 days" chunk is gone

    versions = (await client.get(f"{API}/{doc_id}/versions", headers=admin)).json()
    assert [(v["version_no"], v["ingestion_status"]) for v in versions] == [(2, "indexed"), (1, "superseded")]

    pts = await points(container, doc_id)
    assert len(pts) == st["chunks"]  # only the current version is in the index
    assert all(p.payload["version_no"] == 2 and p.payload["is_active"] for p in pts)
    texts = " ".join(p.payload["text"] for p in pts)
    assert "25 working days" in texts and "20 working days" not in texts
    assert len(v1_points & {str(p.id) for p in pts}) == st["reused"]

    # v1 history is still in PostgreSQL (traceability)
    v1_chunks = (await client.get(f"{API}/{doc_id}/versions/1/chunks", headers=admin)).json()
    assert any("20 working days" in c["text"] for c in v1_chunks["items"])


async def test_failed_new_version_keeps_previous_version_serving(client, container, tenant, token_for, worker) -> None:  # type: ignore[no-untyped-def]
    admin = token_for(tenant.admin_id)
    doc_id = (await upload(client, admin, build_pdf(leave_policy_sections()), roles=[tenant.role_employee])).json()[
        "document_id"
    ]
    await drain(worker)
    before = {str(p.id) for p in await points(container, doc_id)}

    r = await client.post(
        f"{API}/{doc_id}/versions", headers=admin, files={"file": ("scan.pdf", build_scanned_pdf(), "application/pdf")}
    )
    assert r.status_code == 202
    await drain(worker)
    v2 = (await client.get(f"{API}/{doc_id}/versions/2", headers=admin)).json()
    assert v2["ingestion_status"] == "failed"
    assert "scanned" in v2["error_message"].lower()

    doc = (await client.get(f"{API}/{doc_id}", headers=admin)).json()
    assert doc["current_version"] == 1  # v1 still current
    assert {str(p.id) for p in await points(container, doc_id)} == before  # index untouched, no orphans
    async with get_sessionmaker()() as s:
        job = (await s.execute(select(IngestionJob).order_by(IngestionJob.job_id.desc()))).scalars().first()
        assert job.status == "failed" and job.attempts == 1  # permanent error: no pointless retries


async def test_duplicate_and_concurrent_uploads_rejected(client, tenant, token_for, worker) -> None:  # type: ignore[no-untyped-def]
    admin = token_for(tenant.admin_id)
    pdf = build_pdf(leave_policy_sections())
    doc_id = (await upload(client, admin, pdf, roles=[tenant.role_employee])).json()["document_id"]

    # new version while v1 is still queued -> 409
    r = await client.post(f"{API}/{doc_id}/versions", headers=admin,
                          files={"file": ("v2.pdf", build_pdf(leave_policy_sections(25)), "application/pdf")})
    assert r.status_code == 409 and r.json()["error"]["code"] == "ingestion_in_progress"
    await drain(worker)

    r = await upload(client, admin, pdf, roles=[tenant.role_employee], title="Copy")
    assert r.status_code == 409 and r.json()["error"]["code"] == "duplicate_file"
    r = await client.post(f"{API}/{doc_id}/versions", headers=admin, files={"file": ("same.pdf", pdf, "application/pdf")})
    assert r.status_code == 409 and r.json()["error"]["code"] == "duplicate_version"


# ============================================================ permissions
async def test_permission_payload_drives_retrieval_filter(client, container, tenant, token_for, worker) -> None:  # type: ignore[no-untyped-def]
    """The metadata written by Module (ii) is exactly what Module (iii) filters on."""
    admin = token_for(tenant.admin_id)

    def pdf(topic: str) -> bytes:
        return build_pdf([Section(f"{topic} Policy", [f"The {topic} policy says employees receive leave days."])])

    ids = {}
    ids["public_all"] = (await upload(client, admin, pdf("General"), roles=[tenant.role_employee, tenant.role_manager],
                                      classification="public", title="General")).json()["document_id"]
    ids["hr_only"] = (await upload(client, admin, pdf("HR"), roles=[tenant.role_employee, tenant.role_manager],
                                   department_id=tenant.dept_hr, title="HR")).json()["document_id"]
    ids["restricted"] = (await upload(client, admin, pdf("Board"), roles=[tenant.role_manager],
                                      classification="restricted", title="Board")).json()["document_id"]
    ids["managers"] = (await upload(client, admin, pdf("Manager"), roles=[tenant.role_manager],
                                    classification="confidential", title="Mgr")).json()["document_id"]
    await drain(worker)

    assert await visible_docs(container, principal(tenant, "engineer")) == {ids["public_all"]}
    assert await visible_docs(container, principal(tenant, "hrmgr")) == {ids["public_all"], ids["hr_only"], ids["managers"]}
    assert await visible_docs(container, principal(tenant, "admin")) == set(ids.values())
    assert await visible_docs(container, principal(tenant, "other")) == set()  # tenant isolation
    no_role = Principal(999, tenant.company_id, None, tenant.dept_eng, 3, False)
    assert await visible_docs(container, no_role) == set()  # fail closed

    # Narrow permissions via PATCH -> Qdrant payload updated immediately, no re-embedding.
    r = await client.patch(f"{API}/{ids['public_all']}", headers=admin, json={"allowed_role_ids": [tenant.role_manager]})
    assert r.status_code == 200, r.text
    assert await visible_docs(container, principal(tenant, "engineer")) == set()
    async with get_sessionmaker()() as s:
        roles = (await s.execute(select(Chunk.allowed_roles).where(Chunk.document_id == ids["public_all"]))).scalars().all()
        assert roles and all(r == [tenant.role_manager] for r in roles)
        assert (await s.execute(select(func.count()).select_from(IngestionJob).where(IngestionJob.job_type == "reindex"))).scalar() == 0

    # Policy library (UC-04) uses the same rule in SQL
    lib = (await client.get(API, headers=token_for(tenant.hr_manager_id))).json()
    assert {d["document_id"] for d in lib["items"]} == {ids["public_all"], ids["hr_only"], ids["managers"]}
    assert (await client.get(f"{API}/{ids['restricted']}", headers=token_for(tenant.hr_manager_id))).status_code == 404
    assert (await client.get(f"{API}/{ids['hr_only']}/content", headers=token_for(tenant.hr_manager_id))).status_code == 200


async def test_title_change_triggers_incremental_reindex(client, container, tenant, token_for, worker) -> None:  # type: ignore[no-untyped-def]
    admin = token_for(tenant.admin_id)
    doc_id = (await upload(client, admin, build_pdf(leave_policy_sections()), roles=[tenant.role_employee])).json()["document_id"]
    await drain(worker)
    r = await client.patch(f"{API}/{doc_id}", headers=admin, json={"title": "Leave & Absence Policy"})
    assert r.status_code == 200
    assert await drain(worker) == 1  # reindex job
    pts = await points(container, doc_id)
    assert pts and all(p.payload["title"] == "Leave & Absence Policy" and p.payload["is_active"] for p in pts)


async def test_archive_removes_from_index_and_library(client, container, tenant, token_for, worker) -> None:  # type: ignore[no-untyped-def]
    admin = token_for(tenant.admin_id)
    doc_id = (await upload(client, admin, build_pdf(leave_policy_sections()), roles=[tenant.role_employee])).json()["document_id"]
    await drain(worker)
    assert await points(container, doc_id)
    assert (await client.delete(f"{API}/{doc_id}", headers=admin)).status_code == 204
    assert await points(container, doc_id) == []
    eng = token_for(tenant.engineer_id)
    assert (await client.get(f"{API}/{doc_id}", headers=eng)).status_code == 404
    assert (await client.get(API, headers=eng)).json()["total"] == 0
    archived = (await client.get(f"{API}?status=archived", headers=admin)).json()
    assert [d["document_id"] for d in archived["items"]] == [doc_id]


# ========================================================= authz & hardening
async def test_authentication_and_authorisation(client, tenant, token_for, worker) -> None:  # type: ignore[no-untyped-def]
    pdf = build_pdf(leave_policy_sections())
    assert (await upload(client, {}, pdf, roles=[tenant.role_employee])).status_code == 401
    assert (await upload(client, {"Authorization": "Bearer garbage"}, pdf, roles=[1])).status_code == 401
    assert (await upload(client, token_for(tenant.inactive_id), pdf, roles=[1])).status_code == 401
    r = await upload(client, token_for(tenant.engineer_id), pdf, roles=[tenant.role_employee])
    assert r.status_code == 403  # employees cannot upload

    admin = token_for(tenant.admin_id)
    doc_id = (await upload(client, admin, pdf, roles=[tenant.role_employee])).json()["document_id"]
    await drain(worker)
    # Another tenant's admin cannot see, modify, download or archive it (404 - existence not revealed)
    other = token_for(tenant.other_admin_id)
    assert (await client.get(f"{API}/{doc_id}", headers=other)).status_code == 404
    assert (await client.patch(f"{API}/{doc_id}", headers=other, json={"title": "pwned"})).status_code == 404
    assert (await client.get(f"{API}/{doc_id}/versions/1/file", headers=other)).status_code == 404
    assert (await client.delete(f"{API}/{doc_id}", headers=other)).status_code == 404
    # Employees cannot download originals (which still contain PII)
    assert (await client.get(f"{API}/{doc_id}/versions/1/file", headers=token_for(tenant.engineer_id))).status_code == 403
    r = await client.get(f"{API}/{doc_id}/versions/1/file", headers=admin)
    assert r.status_code == 200 and r.content == pdf and r.headers["content-disposition"].startswith("attachment")


async def test_cross_tenant_role_and_department_references_rejected(client, tenant, token_for) -> None:  # type: ignore[no-untyped-def]
    admin = token_for(tenant.admin_id)
    pdf = build_pdf(leave_policy_sections())
    r = await upload(client, admin, pdf, roles=[tenant.other_role])
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_roles"
    r = await upload(client, admin, pdf, roles=[tenant.role_employee], department_id=999)
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_department"
    r = await upload(client, admin, pdf, roles=[])
    assert r.status_code == 422  # at least one role (fail closed)
    r = await upload(client, admin, pdf, roles=[tenant.role_employee], classification="top-secret")
    assert r.status_code == 422


async def test_upload_hardening(client, tenant, token_for, settings) -> None:  # type: ignore[no-untyped-def]
    admin = token_for(tenant.admin_id)
    r = await upload(client, admin, b"MZ\x90\x00not a pdf", roles=[tenant.role_employee])
    assert r.status_code == 422 and r.json()["error"]["code"] == "not_pdf"
    big = b"%PDF-1.7\n" + b"0" * (settings.max_upload_bytes + 2 * 1024 * 1024)
    r = await upload(client, admin, big, roles=[tenant.role_employee])
    assert r.status_code == 413
    # Security headers + request id on every response
    r = await client.get("/health")
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"
    assert len(r.headers["x-request-id"]) >= 16
    async with get_sessionmaker()() as s:
        rejected = (await s.execute(select(AuditLog).where(AuditLog.action == "document.upload_rejected"))).scalars().all()
        assert len(rejected) == 1 and rejected[0].details["reason"] == "not_pdf"


async def test_rate_limit(client, tenant, token_for, settings) -> None:  # type: ignore[no-untyped-def]
    settings.upload_rate_limit_per_minute = 2
    admin = token_for(tenant.admin_id)
    codes = [(await upload(client, admin, b"not pdf", roles=[1])).status_code for _ in range(3)]
    assert codes[-1] == 429


async def test_worker_retries_transient_errors(container, tenant, client, token_for, worker: IngestionWorker, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    admin = token_for(tenant.admin_id)
    doc_id = (await upload(client, admin, build_pdf(leave_policy_sections()), roles=[tenant.role_employee])).json()["document_id"]
    calls = {"n": 0}
    original = container.vector_store.upsert

    async def flaky(points):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        if calls["n"] == 1:
            raise ConnectionError("qdrant temporarily unavailable")
        return await original(points)

    monkeypatch.setattr(container.vector_store, "upsert", flaky)
    assert await worker.run_once()
    async with get_sessionmaker()() as s:
        job = (await s.execute(select(IngestionJob))).scalar_one()
        assert job.status == "queued" and job.attempts == 1 and "ConnectionError" in job.last_error
        job.run_after = job.created_at  # skip back-off for the test
        await s.commit()
    v = (await client.get(f"{API}/{doc_id}/versions/1", headers=admin)).json()
    assert v["ingestion_status"] == "uploaded" and "retried" in v["error_message"]
    assert await worker.run_once()
    v = (await client.get(f"{API}/{doc_id}/versions/1", headers=admin)).json()
    assert v["ingestion_status"] == "indexed" and v["error_message"] is None
