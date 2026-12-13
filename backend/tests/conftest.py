"""Test fixtures.

The suite runs WITHOUT Docker: SQLite (aiosqlite) replaces PostgreSQL, Qdrant
runs in local in-memory mode, the hashing embedder replaces the neural model
and the regex redactor replaces Presidio. Dedicated tests marked ``nlp`` /
``model`` exercise the real Presidio and sentence-transformers components.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from cryptography.fernet import Fernet
from sqlalchemy import event

from app.container import Container, build_container
from app.core.config import Settings
from app.core.ratelimit import limiter
from app.core.security import create_access_token
from app.db.base import Base
from app.db.session import dispose_engine, get_engine, get_sessionmaker
from app.main import create_app
from app.models import Classification, Company, Department, Role, User
from app.worker import IngestionWorker


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        environment="test",
        log_level="WARNING",
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'test.db').as_posix()}",
        qdrant_url=None,
        qdrant_location=":memory:",
        embedding_backend="hashing",
        redaction_engine="regex",
        storage_dir=tmp_path / "storage",
        file_encryption_key=Fernet.generate_key().decode(),
        chunk_target_tokens=120,
        chunk_overlap_tokens=20,
        chunk_min_tokens=10,
        max_upload_mb=2,
        max_pdf_pages=50,
        upload_rate_limit_per_minute=1000,
    )


@pytest_asyncio.fixture
async def container(settings: Settings) -> AsyncIterator[Container]:
    c = build_container(settings)
    engine = get_engine()

    @event.listens_for(engine.sync_engine, "connect")
    def _fk_on(dbapi_conn, _):  # type: ignore[no-untyped-def]
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await c.vector_store.ensure_collection()
    limiter.reset()
    yield c
    await c.vector_store.close()
    await dispose_engine()


@dataclass
class Tenant:
    company_id: int
    dept_hr: int
    dept_eng: int
    role_employee: int
    role_manager: int
    role_hr: int
    admin_id: int
    engineer_id: int  # role Employee, dept Engineering, clearance INTERNAL
    hr_manager_id: int  # role Manager, dept HR, clearance CONFIDENTIAL
    other_company_id: int
    other_admin_id: int
    other_role: int
    inactive_id: int


@pytest_asyncio.fixture
async def tenant(container: Container) -> Tenant:
    async with get_sessionmaker()() as s:
        acme, other = Company(name="ACME Corp"), Company(name="Globex")
        s.add_all([acme, other])
        await s.flush()
        hr, eng = Department(company_id=acme.company_id, name="HR"), Department(company_id=acme.company_id, name="Engineering")
        emp, mgr, hrr = (
            Role(company_id=acme.company_id, role_name="Employee"),
            Role(company_id=acme.company_id, role_name="Manager"),
            Role(company_id=acme.company_id, role_name="HR Officer"),
        )
        other_role = Role(company_id=other.company_id, role_name="Employee")
        s.add_all([hr, eng, emp, mgr, hrr, other_role])
        await s.flush()

        def user(company: int, name: str, **kw):  # type: ignore[no-untyped-def]
            return User(company_id=company, name=name, email=f"{name}@x.test", password_hash="!", **kw)

        admin = user(acme.company_id, "admin", is_admin=True, role_id=hrr.role_id, department_id=hr.department_id,
                     clearance=int(Classification.RESTRICTED))
        engineer = user(acme.company_id, "engineer", role_id=emp.role_id, department_id=eng.department_id,
                        clearance=int(Classification.INTERNAL))
        hr_mgr = user(acme.company_id, "hrmgr", role_id=mgr.role_id, department_id=hr.department_id,
                      clearance=int(Classification.CONFIDENTIAL))
        inactive = user(acme.company_id, "gone", role_id=emp.role_id, is_active=False)
        other_admin = user(other.company_id, "otheradmin", is_admin=True, role_id=other_role.role_id,
                           clearance=int(Classification.RESTRICTED))
        s.add_all([admin, engineer, hr_mgr, inactive, other_admin])
        await s.commit()
        return Tenant(
            company_id=acme.company_id, dept_hr=hr.department_id, dept_eng=eng.department_id,
            role_employee=emp.role_id, role_manager=mgr.role_id, role_hr=hrr.role_id,
            admin_id=admin.user_id, engineer_id=engineer.user_id, hr_manager_id=hr_mgr.user_id,
            other_company_id=other.company_id, other_admin_id=other_admin.user_id, other_role=other_role.role_id,
            inactive_id=inactive.user_id,
        )


@pytest.fixture
def token_for(settings: Settings, tenant: Tenant):  # type: ignore[no-untyped-def]
    """token_for(user_id) -> bearer header. Claims mirror the DB row (as Module i would issue)."""
    profiles = {
        tenant.admin_id: (tenant.company_id, tenant.role_hr, tenant.dept_hr, 3, True),
        tenant.engineer_id: (tenant.company_id, tenant.role_employee, tenant.dept_eng, 1, False),
        tenant.hr_manager_id: (tenant.company_id, tenant.role_manager, tenant.dept_hr, 2, False),
        tenant.inactive_id: (tenant.company_id, tenant.role_employee, None, 0, False),
        tenant.other_admin_id: (tenant.other_company_id, tenant.other_role, None, 3, True),
    }

    def make(user_id: int) -> dict[str, str]:
        company, role, dept, clearance, is_admin = profiles[user_id]
        tok = create_access_token(settings, user_id=user_id, company_id=company, role_id=role,
                                  department_id=dept, clearance=clearance, is_admin=is_admin)
        return {"Authorization": f"Bearer {tok}"}

    return make


@pytest_asyncio.fixture
async def client(settings: Settings, container: Container) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(settings, container)
    app.state.container = container  # ASGITransport does not run the lifespan
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.fixture
def worker(settings: Settings, container: Container) -> IngestionWorker:
    return IngestionWorker(settings, container.pipeline, worker_id="test-worker")


async def drain(worker: IngestionWorker, max_jobs: int = 20) -> int:
    """Run queued jobs until the queue is empty."""
    n = 0
    while n < max_jobs and await worker.run_once():
        n += 1
    return n
