# Module (ii): Document Management and Ingestion

**Project:** Corporate Policy Intelligence: Automated Conflict Detection with a Permission-Aware Secure Assistant
**Module owner:** Muhammad Asim (CIIT/FA23-BSE-060/WAH)
**Supervisor:** Ms Mehwish Mukhtar
**Document status:** Living document. Updated alongside the code (last update: 2026-12-13, after the web portal was added)

> The website built on top of this module (login, signup, **admin upload screen**, policy library) is documented in [WEB_PORTAL.md](WEB_PORTAL.md).

> *From the proposal:* "Module (ii), Document Management and Ingestion, ensuring the system can reliably accept, process, and prepare documents such as PDFs for downstream retrieval and analysis, including tagging each document with the metadata (department, security classification, allowed roles, version) that Modules (iii) and (iv) depend on."

---

## Contents

1. [Summary and status](#1-summary-and-status)
2. [Requirements traceability](#2-requirements-traceability)
3. [Architecture](#3-architecture)
4. [Ingestion pipeline in detail](#4-ingestion-pipeline-in-detail)
5. [Data model](#5-data-model)
6. [Contracts with the other modules](#6-contracts-with-the-other-modules)
7. [REST API reference](#7-rest-api-reference)
8. [Security measures](#8-security-measures)
9. [Optimisation and performance](#9-optimisation-and-performance)
10. [Testing and verification results](#10-testing-and-verification-results)
11. [How to run](#11-how-to-run)
12. [Configuration reference](#12-configuration-reference)
13. [What still needs to be implemented](#13-what-still-needs-to-be-implemented)
14. [Source file map](#14-source-file-map)

---

## 1. Summary and status

This module accepts PDF policy documents from HR/Admin users. For each document it:

- validates and stores the file encrypted
- extracts the text
- removes personal data (PII)
- splits the text into section-aware chunks of about 400 tokens
- tags every chunk with its permission metadata
- versions the document
- embeds the chunks and indexes them in Qdrant, so the RAG assistant (Module iii) can retrieve them under a permission filter

It then notifies the Conflict Detection Engine (Module iv) that a new version is ready.

| Area | Status |
|---|---|
| PDF upload, validation, encrypted storage | ✅ Implemented and tested |
| PDF parsing with layout signals (headings, header/footer removal) | ✅ Implemented and tested |
| PII redaction (Presidio + spaCy, plus Pakistani CNIC/phone recognisers) | ✅ Implemented and tested with the real models |
| Section-aware chunking (~400 tokens, overlap, heading paths) | ✅ Implemented and tested |
| Metadata: department, classification, allowed roles, version, effective date | ✅ Implemented and tested |
| Versioning with atomic version switch | ✅ Implemented and tested |
| Dense embeddings (bge-small-en-v1.5) + BM25 sparse vectors in Qdrant | ✅ Implemented and tested with the real model |
| Incremental re-indexing (only changed chunks re-embedded) | ✅ Implemented and tested |
| Durable background job queue with retries and crash recovery | ✅ Implemented and tested |
| Audit log of every document action; event outbox for Module (iv) | ✅ Implemented and tested |
| Permission rule exported for Module (iii) (Qdrant filter) and UC-04 (SQL) | ✅ Implemented and tested |
| Alembic migration, Docker image, docker-compose stack | ✅ Implemented (migration verified on SQLite and as PostgreSQL DDL; **not yet run against a live PostgreSQL/Qdrant server**, see §13) |
| Frontend "Document Upload" screen (Module v, also Asim) | ✅ Implemented, see [WEB_PORTAL.md](WEB_PORTAL.md) |
| OCR for scanned PDFs | ⏳ Not started (scanned PDFs are detected and rejected with a clear message) |

---

## 2. Requirements traceability

| SRDS ID | Requirement | Implementation | Verified by |
|---|---|---|---|
| **FR-07** | Admins upload documents; PDFs are parsed | `POST /api/v1/documents`, `ingestion/validation.py`, `ingestion/pdf_parser.py` (PyMuPDF) | `test_upload_ingest_index_main_flow`, `test_parser_*` |
| **FR-08** | PII redaction with Presidio during ingestion | `ingestion/redaction.py` (`PresidioRedactor`); redaction runs **before** anything is chunked, stored or embedded | `test_presidio_*` (real model), `test_regex_redactor_*`, SR-05 assertions in the end-to-end test |
| **FR-09** | Section-aware chunks of ~400 tokens | `ingestion/chunking.py` (`SectionAwareChunker`), token counts from the embedding model's own tokenizer | `test_heading_paths_are_hierarchical`, `test_chunks_never_cross_section_boundaries`, `test_chunk_size_limit_and_overlap_on_long_section` |
| **FR-10** | Metadata per document and chunk (department, classification, allowed roles); versioning | `documents`, `document_roles`, `document_versions`, `chunks` tables; metadata copied onto every chunk and every Qdrant point | `test_upload_ingest_index_main_flow`, `test_new_version_incremental_reindex` |
| **FR-11** | Embeddings (bge-small/MiniLM) stored in Qdrant | `ingestion/embeddings.py`, `ingestion/vector_store.py` | `test_bge_small_embeddings_are_normalised_and_semantic` (real model) |
| **FR-12** | Re-index incrementally only, when documents are updated | Content-hash + deterministic point ids; `pipeline.py` stage 4 | `test_new_version_incremental_reindex` (v2: 2 embedded / 3 reused / 1 deleted in the real run) |
| **FR-13 / PR-01** | 100–500 documents per company (~5–10k chunks) | Single tenant-indexed collection, payload indexes, batching; ~0.5 s per typical document after warm-up (§9) | Real-model run (§10). Load test at 500 documents is still to do (§13) |
| **PR-02** | 5–10% of documents updated monthly without a full re-index | FR-12 mechanism; permission-only edits never re-embed | `test_permission_payload_drives_retrieval_filter` (asserts no re-index job) |
| **SR-05** | PII redacted during ingestion | as FR-08 | as FR-08 |
| **SR-07** | Encryption at rest | Original PDFs encrypted with Fernet (AES-128-CBC + HMAC-SHA256) in `ingestion/storage.py`. Database and Qdrant volumes use disk encryption at deployment (§13) | `test_files_encrypted_at_rest_and_tamper_detected`, `test_wrong_key_cannot_decrypt` |
| **SR-08** | Tenant isolation | `company_id` taken only from the verified JWT; every query is scoped; cross-tenant ids return 404; Qdrant `company_id` is a tenant index | `test_authentication_and_authorisation`, `test_cross_tenant_role_and_department_references_rejected` |
| **SR-09** | Audit logs | `services/audit.py`; written in the same transaction as each change | asserted in the end-to-end tests |
| **SR-01 / FR-14** (enabler) | Permission filter inside the vector query (Module iii) | Payload contract (§6.1) and `services/permissions.py::qdrant_permission_filter` | `test_permission_payload_drives_retrieval_filter` |
| **UC-03** | Upload and Ingest Document (main + alternate flow) | Whole module | end-to-end tests |
| **Table 25** | Ingestion state machine | `IngestionStatus` and `pipeline.py` | `stage_timings` / status assertions |

### Ingestion state machine (SRDS Table 25, as implemented)

```mermaid
stateDiagram-v2
    [*] --> Uploaded: admin uploads (validated, encrypted, job queued)
    Uploaded --> Parsed: PDF parsed (PyMuPDF)
    Parsed --> Redacted: PII redacted (Presidio)
    Redacted --> Chunked: section-aware chunks + metadata stored
    Chunked --> Indexed: embeddings stored in Qdrant, version activated
    Indexed --> Superseded: newer version becomes current
    Uploaded --> Failed: permanent error (e.g. scanned PDF)
    Parsed --> Uploaded: transient error, retry with back-off
    Chunked --> Failed
    Indexed --> [*]
```

`Failed` and `Superseded` are terminal states added to the SRDS diagram. The SRDS transition "Indexed → Uploaded on a new version" is implemented as a *new* `DocumentVersion` row that starts at `Uploaded`, while the old version keeps serving until the new one is `Indexed`.

---

## 3. Architecture

```mermaid
flowchart LR
    A[HR/Admin Portal] -- "multipart PDF + metadata (JWT)" --> API[FastAPI ingestion API]
    API -- "validate, encrypt" --> FS[(Encrypted file store)]
    API -- "document, version, job, audit (1 transaction)" --> PG[(PostgreSQL)]
    W[Ingestion worker x N] -- "claim job: FOR UPDATE SKIP LOCKED" --> PG
    W -- decrypt --> FS
    W -- "parse, redact, chunk" --> W
    W -- "dense + sparse vectors, payload" --> Q[(Qdrant)]
    W -- "chunks, status, outbox event" --> PG
    PG -. "document.version.indexed" .-> M4[Module iv: Conflict Detection]
    Q -. "permission-filtered search" .-> M3[Module iii: RAG]
```

The design follows the SRDS separation of the retrieval, inference and admin services:

- **API and worker are separate processes**, built from the same image. The API never does heavy NLP work, so uploads return in milliseconds with `202 Accepted`. Workers can be scaled out independently (`docker compose up --scale worker=3`).
- **The job queue lives in PostgreSQL.** There is no extra broker (Redis/RabbitMQ) to deploy and secure inside the company network, jobs survive restarts, and `SKIP LOCKED` lets many workers share the queue safely.
- **A transactional outbox** (`domain_events`) decouples this module from Module (iv). Events are written in the same transaction as the state change, so none are lost and none are phantom.

---

## 4. Ingestion pipeline in detail

### 4.1 Upload (synchronous, inside the API request)

1. **Rate limit:** 30 uploads per minute per user (configurable).
2. **Size limit:** checked against `Content-Length` before the body is read (ASGI middleware) and again while streaming. The default limit is 25 MB.
3. **Metadata validation:** title, classification (`public|internal|confidential|restricted` or 0–3), at least one allowed role, and an optional department. Department and roles must belong to the caller's company.
4. **File validation** (`validation.py`): the `%PDF-` signature is checked (Content-Type and extension are never trusted), the PDF must open in PyMuPDF, encrypted PDFs are rejected, and the page limit (500) is enforced. Rejected uploads are written to the audit log.
5. **Duplicate detection:** the SHA-256 of the file is compared against the tenant's documents and the document's earlier versions, returning 409 with the existing document id.
6. **Store:** the file is encrypted (Fernet) under a random key and written atomically. Then the `Document`, `DocumentRole`, `DocumentVersion` (status `uploaded`), `IngestionJob` and `AuditLog` rows are committed in one transaction. If the DB write fails, the stored file is deleted (compensation).

### 4.2 Worker stages (asynchronous)

| Stage | What happens | Key design decisions |
|---|---|---|
| **Parse** | PyMuPDF extracts text with font size and bold flags per line | Unicode NFKC, ligature and zero-width cleanup. Running headers/footers are removed so they don't pollute every chunk: text repeated in the top/bottom 8% of at least half the pages, page labels ("Page 3 of 9"), and small print in the margins. The last rule also works for one-page documents; the body font size is measured outside the margins. Hyphenated line breaks are re-joined. Scanned PDFs (<10 chars/page) fail with a clear "OCR not enabled" message instead of producing empty indexes. |
| **Redact** | Presidio analyzes text in batches of ~20k characters | Entities redacted: PERSON, EMAIL, PHONE (with PK region), PK_CNIC (custom recogniser), CREDIT_CARD, IBAN, IP_ADDRESS, US_SSN. **DATE_TIME, LOCATION and URL are deliberately not redacted**, because "20 working days" or "effective 1 July" are exactly the facts the assistant answers from and Module (iv) compares. A **PERSON false-positive filter** keeps policy phrases (found in the real-model run: spaCy tagged "Sick Leave" and "Finance Controller" as people). A deterministic regex pass runs afterwards as defence in depth. Redacted spans become typed placeholders such as `[EMAIL]`. |
| **Chunk** | Section-aware chunking (§4.3) | Chunk rows are stored with denormalised permission metadata (FR-10). Re-runs delete and rebuild them (idempotent). |
| **Embed and index** | Only new or changed chunks are embedded; dense (bge-small, 384-d, normalised) and sparse (BM25) vectors are upserted in batches of 128 | New points are written **inactive** (`is_active=false`, no permission fields), so they are invisible and fail every permission filter until activation. |
| **Activate** | In one DB transaction holding a row lock on the document: full payloads are written, removed chunks deleted from Qdrant, the old version marked `superseded`, `current_version` moved, the audit entry and the `document.version.indexed` event written | **Retrieval never sees a half-ingested version, and a failed v2 leaves v1 serving.** The lock serialises with concurrent permission edits. |

### 4.3 Section-aware chunking algorithm (FR-09)

1. **Heading detection.** A block is a heading if it is short (≤15 words, ≤120 chars), does not end like a sentence, and is either larger than the body font (×1.15), bold, ALL CAPS, or numbered (`1.2`, `Section 3`, `Article IV`) and title-cased. The title-case rule prevents numbered body sentences such as "2. Leave must be approved by the manager" from becoming headings.
2. **Hierarchy.** Levels come from the numbering depth (`2.3.1` is level 3) or the font-size rank. A stack produces heading paths such as `Leave Policy > Annual Leave > Carry Forward`.
3. **Small sections** (< 40 tokens) are merged with their heading kept inline. A sub-section merges **back** into its parent (`2.1 Carry Forward` stays with `2. Annual Leave`). Only real fragments (`Scope: All staff.`) are merged forward into the next topic; a short but complete clause under its own top-level heading stays a chunk of its own. These rules came from issues seen in the web portal's *Indexed sections* panel.
4. **Packing.** Paragraphs are packed up to 400 tokens. Oversized paragraphs split at sentence boundaries, and oversized sentences at word boundaries. Consecutive chunks of the same section share up to 50 tokens of trailing sentences (overlap). **Chunks never cross section boundaries.**
5. **Embedded text** = `"<title> > <heading path>\n\n<chunk text>"`. The context makes a chunk under a generic heading such as "Eligibility" retrievable.

**Why 400 tokens:** bge-small and MiniLM accept at most 512 tokens. 400 tokens of body text plus the heading prefix stays under that limit, so nothing is silently truncated, while still holding a complete policy clause. Token counts come from the embedding model's own WordPiece tokenizer, so "400 tokens" is exact rather than a word-count estimate.

### 4.4 Incremental re-indexing (FR-12 / PR-02)

```
point_id = UUIDv5(company_id : document_id : sha256(embedded_text) : occurrence)
reuse    = new_ids ∩ ids_of_current_version ∩ ids_that_really_exist_in_qdrant
embed    = new_ids − reuse
delete   = ids_of_current_version − new_ids
```

- An unchanged section keeps its vector across versions. Only its payload (version number, chunk id, page) is updated.
- Permission-only changes (`PATCH` of roles, classification or department) **never re-embed**. They are a single filtered `set_payload` call.
- A title change re-embeds automatically (the title is part of the embedded text) through a `reindex` job.
- An embedding-model upgrade is handled with `POST /documents/{id}/reindex`. A collection with a different vector size is refused at start-up.
- The "really exists" check self-heals: if Qdrant lost points, they are re-embedded instead of being silently missing.

**Measured (real models):** leave policy v1→v2 (20→25 days plus one new section) re-embedded 2 chunks, reused 3 and deleted 1.

---

## 5. Data model

Tables follow the SRDS ER diagram (Figure 8). Columns added beyond the ER are marked with \*.

| Table | Purpose | Notable columns |
|---|---|---|
| `documents` | Logical policy document | `company_id`, `department_id` (NULL = company-wide), `title`, `classification` (0–3), `current_version`, `latest_version_no`\*, `status`\* (active/archived), `created_by`\* |
| `document_roles` | ER `DOCUMENTROLE`: allowed roles | PK (`document_id`, `role_id`) |
| `document_versions` | One row per uploaded file | `version_no`, `ingestion_status`, `uploaded_at`, `effective_date`\*, `change_note`\*, `file_sha256`\*, `storage_key`\*, `page_count`\*, `embedding_model`\*, `stats`\* (JSON), `stage_timings`\* (JSON), `redacted_text`\*, `error_message`\* |
| `chunks` | ER `CHUNK` | `text`, `heading_path`\*, `page_start/end`\*, `token_count`\*, `content_hash`\*, `department_id`, `classification`, `allowed_roles` (JSON), `vector_ref` (Qdrant point id) |
| `ingestion_jobs`\* | Durable job queue | `job_type` (ingest/reindex), `status`, `attempts`, `run_after`, `locked_at`, `locked_by`, `last_error` |
| `domain_events`\* | Outbox for other modules | `event_type`, `payload`, `consumed_at`, `consumed_by` |
| `audit_logs` | ER `AUDITLOG` (owned by Module i, written by this module) | `action`, `entity_type`\*, `entity_id`\*, `details`\* (JSON), `ip_address`\* |
| `companies`, `departments`, `roles`, `users` | **Owned by Module (i).** Defined here minimally so this module can run standalone | `users.clearance`, `users.is_admin`\*, `users.is_active`\* |

Classification and clearance share one integer scale: `0 PUBLIC, 1 INTERNAL, 2 CONFIDENTIAL, 3 RESTRICTED`. A user may read a document when `clearance >= classification`.

The schema is created by the Alembic migration `alembic/versions/20261213_0001_module_ii_document_ingestion_schema.py`.

---

## 6. Contracts with the other modules

### 6.1 For Module (iii), the Permission-Aware RAG Pipeline (Qdrant payload)

Collection: `policy_chunks`. Named vectors: `dense` (384-d, cosine) and `sparse` (BM25 term weights, `modifier=IDF`).

| Payload field | Type | Indexed | Meaning |
|---|---|---|---|
| `company_id` | keyword (string) | ✅ `is_tenant` | Tenant id |
| `document_id`, `version_no`, `chunk_id`, `chunk_index` | int | `document_id` ✅ | Citations: `chunk_id` is `chunks.chunk_id` in PostgreSQL |
| `department_id` | int or null | ✅ | null means company-wide |
| `company_wide` | bool | ✅ | `department_id is null` |
| `classification` | int 0–3 | ✅ | requires `<= user.clearance` |
| `allowed_roles` | int[] | ✅ | requires `user.role_id IN allowed_roles` |
| `is_active` | bool | ✅ | **must be `true`**: only the current version's points are active |
| `title`, `heading_path`, `page_start`, `page_end`, `effective_date`, `text` | | | Answer generation and citations without a DB round-trip |

**Use the ready-made filter.** It is the same rule the policy library uses, so the two can't drift apart:

```python
from app.services.permissions import qdrant_permission_filter
from app.ingestion.embeddings import BGE_QUERY_INSTRUCTION      # bge needs this prefix for QUERIES
from app.ingestion.sparse import encode_query                   # same tokenizer/hash as ingestion

flt = qdrant_permission_filter(principal)   # tenant + is_active + clearance + role + department
dense = embedder.embed([BGE_QUERY_INSTRUCTION + question])[0]
sparse = encode_query(question)
client.query_points("policy_chunks",
    prefetch=[models.Prefetch(query=dense, using="dense", filter=flt, limit=30),
              models.Prefetch(query=models.SparseVector(indices=sparse.indices, values=sparse.values),
                              using="sparse", filter=flt, limit=30)],
    query=models.FusionQuery(fusion=models.Fusion.RRF), limit=20)   # then rerank -> top 5 (FR-15)
```

The filter **fails closed**: a user without a role matches nothing, and an inactive or partially written point has no permission fields, so it never matches.

### 6.2 For Module (iv), the Conflict Detection Engine (events)

Read unconsumed rows from `domain_events` with `SELECT … FOR UPDATE SKIP LOCKED`, process them, then set `consumed_at` / `consumed_by`.

| `event_type` | Payload | Expected reaction |
|---|---|---|
| `document.version.indexed` | `{document_id, version_id, version_no, previous_version_no}` | Run UC-06 on that version (UC-03 step 7). Statements can be built from `chunks` or `document_versions.redacted_text`. Conflicts on `previous_version_no` are now outdated (SRDS "current versions" check). |
| `document.metadata.updated` | `{document_id, changes:[...]}` | The document's scope changed, so re-check its pairs (scope check, FR-25). |
| `document.archived` | `{document_id}` | Close or dismiss open conflicts that involve the document. |

The impact preview (UC-09) can reuse `parse_pdf` → `redactor` → `SectionAwareChunker` on a draft **without** indexing it.

### 6.3 For Module (i), Authentication (token format)

This module only **verifies** tokens. Module (i) must issue HS256 JWTs signed with the shared `JWT_SECRET` and containing these claims:

`sub` (user id), `company_id`, `role_id`, `department_id`, `clearance`, `is_admin`, `iss=cpi-auth`, `aud=cpi-api`, `iat`, `exp`, `type="access"`

See `app/core/security.py::create_access_token`, the reference implementation. On every request the user is re-loaded from the database, so deactivation and role or clearance changes apply immediately rather than when the token expires.

---

## 7. REST API reference

Base path `/api/v1`. All endpoints need `Authorization: Bearer <JWT>`. Interactive docs are at `/docs` (disabled in production).

| Method and path | Who | Purpose |
|---|---|---|
| `POST /documents` (multipart: `file`, `title`, `classification`, `allowed_role_ids`, `department_id?`, `description?`, `effective_date?`, `change_note?`) | Admin | Upload a new document. Returns **202** with `status_url` |
| `POST /documents/{id}/versions` (multipart: `file`, `effective_date?`, `change_note?`) | Admin | Upload a new version (incremental re-index) |
| `GET /documents?page&page_size&status&department_id&classification&q` | Any | Admins see all tenant documents; employees see **only permitted** ones (UC-04) |
| `GET /documents/{id}` | Any | Admins get details plus the version history; employees get the document if permitted, otherwise 404 |
| `GET /documents/{id}/content` | Any (if permitted) | PII-redacted text of the current version (policy-library viewer) |
| `PATCH /documents/{id}` (JSON) | Admin | Change title, description, department, classification or roles; Qdrant is updated before the DB commit |
| `DELETE /documents/{id}` | Admin | Archive: removed from the index immediately, history kept |
| `GET /documents/{id}/versions` | Admin | Version history with stats and timings |
| `GET /documents/{id}/versions/{n}` | Admin | **Poll ingestion status** after an upload |
| `GET /documents/{id}/versions/{n}/chunks` | Admin | Inspect chunks (for debugging or the demo) |
| `GET /documents/{id}/versions/{n}/file` | Admin | Download the original PDF (decrypted, `attachment`, audited) |
| `POST /documents/{id}/reindex` | Admin | Re-index the current version |
| `GET /health`, `GET /ready` | Public | Liveness, and readiness (DB + Qdrant) |

Errors use one shape: `{"error": {"code": "...", "message": "..."}, "request_id": "..."}`. Notable codes: `not_pdf`, `encrypted_pdf`, `scanned_pdf`, `too_many_pages`, `duplicate_file`, `duplicate_version`, `ingestion_in_progress`, `invalid_roles`, `invalid_department`, `rate_limited`, `payload_too_large`.

---

## 8. Security measures

| Threat | Mitigation |
|---|---|
| Malicious upload (executable or HTML renamed `.pdf`) | PDF magic-byte check, structural parse, content-type allow-list; rejections are audited |
| Decompression or size bombs, DoS | Body-size limit before reading, page limit, extracted-text limit, per-user rate limit, heavy work off the request path |
| Path traversal through the filename | Files are stored under random UUID keys; the filename is display-only and sanitised; storage paths are verified to stay under the root |
| Data theft from disk (SR-07) | Fernet authenticated encryption of originals; tampering detected on read; production refuses to start without a key |
| PII exposure (SR-05) | Redaction before chunking, storage and embedding. Chunks, vectors, payloads and the library view contain no PII. Only admins can download the original (audited) |
| Cross-tenant access (SR-08) | Tenant comes only from the verified token; every query is scoped; 404 for other tenants (no existence oracle); foreign role and department ids rejected |
| Privilege escalation | Admin-only write endpoints; user re-loaded from the DB on every request; inactive users rejected |
| Forged or abused tokens | Algorithm allow-list (blocks `alg:none`), issuer, audience, expiry and `type` checks; claim types validated; ≥32-character secret enforced |
| Restricted chunks reaching the LLM (SR-01, enabler) | Permission metadata on every point; inactive-until-complete points; fail-closed filter; permission edits applied to Qdrant **before** the DB commit, with compensation on failure |
| Race between a permission edit and ingestion | Row lock on the document during activation; the activation re-reads the latest permissions |
| Stale or archived policies being answered | Archive deletes the points; superseded versions are removed from the index |
| Information leakage in errors and logs | Generic 500 responses with a request id; validation errors exclude raw input; logs hold ids and counts, never document text |
| Browser attacks on the API origin | `nosniff`, `X-Frame-Options: DENY`, strict CSP, `no-store`, a CORS allow-list with no credentials, downloads as `attachment` |
| Accountability (SR-09) | Audit entries for upload, new version, metadata change (before/after diff), archive, re-index, download, rejected upload, indexed and failed |
| External data exposure (SR-04) | The embedding model is baked into the Docker image and runs offline (`HF_HUB_OFFLINE=1`); no external API calls |
| Container hardening | Non-root user, only the API port published, PostgreSQL and Qdrant on an internal network, Qdrant API key |

---

## 9. Optimisation and performance

- **Non-blocking API:** uploads return `202` in milliseconds. CPU work (PyMuPDF, spaCy, PyTorch) runs in worker threads or processes, never on the event loop.
- **Incremental re-indexing:** a typical policy update re-embeds only the changed sections (measured: 2 of 5 chunks).
- **Payload-only permission updates:** one filtered Qdrant call, with zero re-embedding.
- **Batching:** embeddings in batches of 32; Qdrant upserts and payload updates in batches of 128 per request (`batch_update_points`); Presidio processes ~20k characters per NLP call instead of one call per paragraph.
- **Model warm-up** at worker start (the first real-model run showed a ~46 s cold load on the first document).
- **Qdrant:** a single collection with `company_id` as the tenant index (`is_tenant=true`), so Qdrant co-locates each tenant's data. Payload indexes on every filtered field; HNSW `m=16, ef_construct=128`. At 5–10k × 384-d vectors (~15 MB) the collection fits in RAM, so quantization isn't needed.
- **Payload carries the chunk text and citation fields,** so Module (iii) can answer without a PostgreSQL round-trip.
- **PostgreSQL:** composite indexes for the hot queries (`company_id,status`, `document_id,file_sha256`, `status,run_after`, …), connection pooling with pre-ping, bulk chunk inserts.
- **Horizontal scaling:** `SKIP LOCKED` lets any number of worker replicas share the queue.

**Measured on the development laptop** (Windows, CPU only, real Presidio + bge-small, after warm-up):

| Document | Pages | Chunks | PII redacted | Total time |
|---|---|---|---|---|
| Remote Work Policy | 1 | 2 | 0 | 0.47 s |
| Finance Travel Policy | 1 | 2 | 3 | 0.55 s |
| IT Security Policy | 1 | 1 | 2 | 0.58 s |
| Leave Policy v2 (incremental) | 1 | 5 | 5 | 1.01 s |

Per-stage timings for every version are stored in `document_versions.stage_timings` (`parse`, `redact`, `chunk`, `embed_index`, `activate`, `total`). They are ready to use in the performance chapter of the report.

---

## 10. Testing and verification results

```
cd backend
.venv\Scripts\python -m pytest            # all 69 tests (~55 s, includes the real models)
.venv\Scripts\python -m pytest -m "not nlp and not model"   # fast suite (~10 s)
```

The suite **runs without Docker**: SQLite replaces PostgreSQL, Qdrant runs in in-memory mode, a hashing embedder and the regex redactor replace the neural models, and the tests marked `nlp` / `model` run the real Presidio and bge-small.

| File | Tests | Covers |
|---|---|---|
| `test_parsing_chunking.py` | 16 | Parsing, header/footer removal (including one-page documents), scanned-PDF detection, heading hierarchy, section boundaries, size limits, overlap, small-section merging (backward into the parent; no cross-topic merge of complete clauses), page ranges |
| `test_security_units.py` | 31 | Malicious uploads, encrypted PDFs, page limit, filename sanitisation, encryption at rest and tamper detection, regex and Presidio redaction (including the false-positive regression), JWT attacks (expired, wrong audience/issuer, `alg:none`, forged, wrong claim types), production config guard, BM25 encoding |
| `test_ingestion_api.py` | 12 | End-to-end UC-03, incremental v2, failed v2 keeps v1 serving, duplicate and concurrent upload rejection, the **permission filter across 4 users and 2 tenants**, title-change re-index, archive, authentication and authorization, cross-tenant references, upload hardening, rate limit, transient-error retry |
| `test_real_embedder.py` | 1 | Real bge-small: 384-d, normalised, "vacation days" matches "annual leave" |
| `test_auth_org.py` | 9 | Login/signup/organisation baseline used by the web portal (see [WEB_PORTAL.md](WEB_PORTAL.md) §8) |

**Latest result (2026-12-13): 69 passed.** The website also has an end-to-end browser test (`frontend/e2e/journey.mjs`) that uploads documents through the UI and waits for them to be indexed; it passes.

**Manual end-to-end run** through the HTTP API, with the real Presidio + bge-small and embedded Qdrant (Docker-free mode): 4 policies uploaded with different permissions, then a v2 leave policy.

- All documents were indexed. The incremental v2 re-embedded 2 chunks and reused 3.
- An engineer (Employee/Engineering/INTERNAL) saw only `Leave Policy` and `Remote Work Policy`. A Finance manager (CONFIDENTIAL) additionally saw `Finance Travel Policy`. The RESTRICTED IT Security policy returned 404 for the engineer, and the engineer's upload attempt returned 403.
- This run found and fixed two real defects: `CORS_ORIGINS` in `.env` crashed start-up, and PERSON false positives ("Sick Leave", "Finance Controller"). Both are now covered by tests.

**Migrations:** `alembic upgrade` / `downgrade` / `upgrade` verified on SQLite; `alembic check` reports no drift between the models and the migration; PostgreSQL DDL renders correctly (`alembic upgrade head --sql`).

---

## 11. How to run

### Option A: Docker-free (Windows development and demo)

```powershell
cd backend
python -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt
.venv\Scripts\python -m spacy download en_core_web_sm
copy .env.example .env      # then set JWT_SECRET + FILE_ENCRYPTION_KEY (commands are in the file)
                            # and uncomment the 4 "Docker-free development" lines
.venv\Scripts\alembic upgrade head
.venv\Scripts\python -m scripts.seed_dev          # prints demo tokens
.venv\Scripts\python -m scripts.make_sample_pdfs  # writes samples\*.pdf
.venv\Scripts\uvicorn app.main:create_app --factory --port 8000
```

Open http://localhost:8000/docs, click **Authorize**, paste the HR Admin token, and use `POST /api/v1/documents`.

### Option B: Docker (target deployment, SRDS: Docker on Linux)

```bash
cp backend/.env.example backend/.env    # set secrets; set ENVIRONMENT=production for real deployments
docker compose up -d --build
docker compose run --rm api alembic upgrade head
docker compose run --rm api python -m scripts.seed_dev   # development only
docker compose up -d --scale worker=2                    # optional: more ingestion throughput
```

---

## 12. Configuration reference

All settings are environment variables (see `backend/.env.example`). The most important:

| Variable | Default | Notes |
|---|---|---|
| `ENVIRONMENT` | development | `production` enforces a strong `JWT_SECRET`, requires `FILE_ENCRYPTION_KEY`, forbids `*` CORS, and disables `/docs` |
| `JWT_SECRET`, `JWT_ISSUER`, `JWT_AUDIENCE` | | Must match Module (i) |
| `FILE_ENCRYPTION_KEY` | none | Fernet key. **Back it up**: without it, stored originals cannot be decrypted |
| `DATABASE_URL` | postgres | `sqlite+aiosqlite:///…` for Docker-free development |
| `QDRANT_URL` / `QDRANT_API_KEY` / `QDRANT_PATH` | | `QDRANT_PATH` selects embedded Qdrant (single process) |
| `MAX_UPLOAD_MB`, `MAX_PDF_PAGES`, `UPLOAD_RATE_LIMIT_PER_MINUTE` | 25, 500, 30 | Upload limits |
| `CHUNK_TARGET_TOKENS`, `CHUNK_OVERLAP_TOKENS`, `CHUNK_MIN_TOKENS` | 400, 50, 40 | FR-09 |
| `EMBEDDING_MODEL`, `EMBEDDING_DIM` | BAAI/bge-small-en-v1.5, 384 | `sentence-transformers/all-MiniLM-L6-v2` is the SRDS alternative |
| `REDACTION_ENGINE`, `REDACTION_SPACY_MODEL` | presidio, en_core_web_sm | `en_core_web_lg` gives better name recall (larger download) |
| `RUN_WORKER_IN_PROCESS` | false | true only for single-process development |
| `WORKER_JOB_MAX_ATTEMPTS`, `WORKER_LEASE_SECONDS` | 3, 900 | Retry and crash recovery |

---

## 13. What still needs to be implemented

Ordered by priority. Items marked 🔗 need coordination with Maaz.

**Must do before the final evaluation**

1. **Run the Docker stack against a live PostgreSQL 16 + Qdrant server.** Docker Desktop was not running during development, so every test so far used SQLite and embedded Qdrant. Start Docker Desktop, run Option B (§11), upload the samples, and confirm that the `SKIP LOCKED` queue and the `is_tenant` payload index behave as expected (payload indexes have no effect in embedded Qdrant).
2. ~~Frontend: HR/Admin "Document Upload" screen~~ **Done.** See [WEB_PORTAL.md](WEB_PORTAL.md).
3. 🔗 **Integrate with Module (i):** a working baseline (signup, login, logout with token revocation, users/roles/departments management) now exists in `app/services/auth.py` so the website works end to end. Maaz extends it (AccessRule, LDAP/AD, password reset, MFA) and keeps the JWT claims in §6.3 unchanged.
4. 🔗 **Module (iv) event consumer** for `document.version.indexed` (§6.2), plus a test that a seeded conflict (`samples/finance_travel_policy.pdf` says 18 days, the leave policy says 20) is detected after ingestion.
5. **Load test for PR-01:** ingest 500 generated documents (~10k chunks) and record throughput and Qdrant memory for the report.
6. **TLS (SR-07 "TLS"):** put the API behind an nginx or Caddy reverse proxy with an internal CA certificate. Also enable disk encryption (LUKS/BitLocker) for the PostgreSQL, Qdrant and file-store volumes; the application already encrypts the original files itself.

**Should do (quality and evaluation)**

7. **Redaction evaluation:** hand-label PII in ~20 real policy documents and report Presidio precision and recall. Consider `en_core_web_lg` if name recall is low.
8. **Retrieval-quality check** jointly with Module (iii): measure recall@5 (PR-04 ≥ 0.85) with the current chunk size, and tune `CHUNK_TARGET_TOKENS` (300 vs 400 vs 500) on that metric.
9. **CI pipeline** (GitHub Actions): run `pytest -m "not model"` and `ruff` on every push.
10. **Rate limiting across replicas:** the in-process limiter is per-process. Add nginx `limit_req` (or Redis) when running several API replicas.

**Could do (extensions, possibly future work in the report)**

11. **OCR for scanned PDFs** (Tesseract through PyMuPDF `get_textpage_ocr`). Scanned PDFs are currently rejected with code `scanned_pdf`.
12. **DOCX support** (python-docx → the same block model → the same chunker).
13. **Table-aware and multi-column parsing** (PyMuPDF `find_tables()`); the current reading order assumes a single column.
14. **Malware scanning** of uploads (ClamAV sidecar) before storage.
15. **Retention policy:** purge the encrypted originals and chunk rows of very old superseded versions after N years.
16. **Prompt-injection heuristics:** flag chunks containing text like "ignore previous instructions" for Module (iii)'s output check.
17. **Rollback to an earlier version** (re-activate version *n* through a re-index job).

---

## 14. Source file map

```
FYP/
├── docker-compose.yml                    PostgreSQL + Qdrant + API + worker + web
├── docs/MODULE_II_DOCUMENT_INGESTION.md  this document
├── docs/WEB_PORTAL.md                    the website (login, signup, admin upload, library)
├── frontend/                             Next.js web portal
└── backend/
    ├── Dockerfile, requirements*.txt, pyproject.toml, .env.example, alembic.ini
    ├── alembic/versions/…0001…py         schema migration
    ├── app/
    │   ├── main.py                       FastAPI app factory, middleware, lifespan
    │   ├── worker.py                     durable job worker (SKIP LOCKED, leases, retries)
    │   ├── container.py                  builds services once per process
    │   ├── core/   config, security (JWT), errors, logging, middleware, rate limit, upload limit
    │   ├── db/     declarative base (portable types), async session
    │   ├── models/ tenant (Module i), document, jobs (queue + outbox), audit
    │   ├── schemas/documents.py          request/response validation
    │   ├── api/    deps (auth), routes/documents.py, routes/health.py
    │   ├── services/documents.py         use-cases: create, version, update, archive, list…
    │   ├── services/permissions.py       ONE access rule -> Python / SQL / Qdrant filter
    │   ├── services/audit.py             audit log + outbox events
    │   └── ingestion/
    │       ├── validation.py             upload validation
    │       ├── storage.py                encrypted file store
    │       ├── pdf_parser.py             PyMuPDF parsing + cleaning
    │       ├── redaction.py              Presidio / regex PII redaction
    │       ├── chunking.py               section-aware chunker
    │       ├── embeddings.py             sentence-transformers / test embedder
    │       ├── sparse.py                 BM25 sparse vectors
    │       ├── vector_store.py           Qdrant schema + batched writes
    │       └── pipeline.py               state machine orchestration
    ├── scripts/  seed_dev.py, make_sample_pdfs.py
    ├── samples/  generated demo PDFs
    └── tests/    69 tests + pdf_factory.py
```
