# Web Portal: Login, Signup, Admin Document Upload and Policy Library

**Project:** Corporate Policy Intelligence (FYP: Muhammad Asim and Maaz Tahir, supervised by Ms Mehwish Mukhtar)
**Part of:** Module (v) HR/Admin Portal frontend and Module (vi) Employee Portal (Asim), with a baseline of Module (i) Authentication (owned by Maaz; built here so the portal works end to end)
**Last updated:** 2026-12-13

This document explains **what the website can do today, for each type of user**, how it is built, how it is secured and tested, and what is still missing. The document-processing backend behind it is described in [MODULE_II_DOCUMENT_INGESTION.md](MODULE_II_DOCUMENT_INGESTION.md).

---

## Contents

1. [Summary and status](#1-summary-and-status)
2. [What users can do](#2-what-users-can-do)
3. [How access works](#3-how-access-works)
4. [Screens](#4-screens)
5. [Architecture](#5-architecture)
6. [Security measures](#6-security-measures)
7. [Backend endpoints added for the portal](#7-backend-endpoints-added-for-the-portal)
8. [Testing and verification](#8-testing-and-verification)
9. [How to run](#9-how-to-run)
10. [Known limitations and what still needs to be implemented](#10-known-limitations-and-what-still-needs-to-be-implemented)
11. [Source file map](#11-source-file-map)

---

## 1. Summary and status

| Feature | SRDS reference | Status |
|---|---|---|
| Landing page | | ✅ |
| **Sign up:** create a new organisation (creator becomes HR/Admin) | FR-01 | ✅ |
| **Sign up:** employee joins an organisation with a company join code | FR-01 | ✅ |
| **Log in / Log out** (token revoked on logout) | FR-01, FR-02, UC-01 | ✅ |
| **Admin: Document Upload screen** with metadata and permissions | Table 20 "Document Upload", UC-03 | ✅ |
| Admin: live ingestion status (Uploaded → Parsed → PII removed → Sectioned → Indexed) | Table 20 "shows their ingestion status" | ✅ |
| Admin: document list with search and filters | | ✅ |
| Admin: document details, version history, upload a new version, edit metadata and permissions, re-index, archive, download the original, inspect indexed sections | FR-10, FR-12 | ✅ |
| **Admin: Users & access:** join code, departments, roles, and each user's role, department, clearance, admin flag and active status | Table 20 "User and Access Management", UC-02 (baseline) | ✅ |
| **Employee: Policy library:** browse permitted documents, read the PII-free text | FR-31, UC-04 | ✅ |
| Responsive layout (desktop and mobile) | | ✅ |
| AI Assistant chat, Conflict Dashboard, Impact Preview, Analytics, Audit-log viewer | FR-26–FR-32 | ⏳ Not started. They depend on Modules (iii) and (iv) |

---

## 2. What users can do

There are two kinds of users (SRDS Table 1).

### 2.1 HR / Admin

| Task | Where | What happens |
|---|---|---|
| **Create an organisation** | `/signup` → *New organisation* | A private workspace is created with default departments (Human Resources, Engineering, Finance, Operations) and roles (Employee, Manager, HR Officer, Executive). You become its HR/Admin with Restricted clearance. |
| **Log in / out** | `/login`, sidebar → *Log out* | Logging out invalidates the session on the server, so a copied session stops working. |
| **Upload a policy PDF** | *Upload* (`/admin/documents/upload`) | 1) Pick or drag a PDF (checked instantly: PDF signature, ≤ 25 MB). 2) Title (pre-filled from the file name), description, effective date, version note. 3) **Who can access it:** classification (Public / Internal / Confidential / Restricted), department (or company-wide), allowed roles. An upload progress bar is shown, then the document page opens. |
| **Watch processing live** | Document page | A 5-step tracker updates every 2 seconds. When it finishes you see how many sections were indexed, how many were newly embedded or reused, how much personal data was removed (by type), and the processing time. |
| **Upload a new version** | Document page → *Upload new version* | Only changed sections are re-processed. The previous version keeps serving users until the new one is ready. If the new file fails (for example a scanned PDF), the old version stays live and the error is shown. |
| **Change who can see a document** | Document page → *Edit details* | Classification, department and roles take effect in search **immediately**, without re-processing. A title change triggers a quick background re-index. |
| **Check exactly what the AI will see** | Document page → *Indexed sections* | Each section with its heading path, page and token count, after personal data was removed. |
| **Download the original PDF** | Version history → *Download* | Admin-only, and every download is recorded in the audit log. |
| **Re-index / Archive** | Document page | *Archive* removes the document from search and the library immediately (history kept). The confirmation is shown on the page. |
| **Find documents** | *Documents* (`/admin/documents`) | Search by title, filter by classification and active/archived. Statuses refresh automatically while anything is processing. |
| **Invite employees** | *Users & access* | Copy the 12-character join code and share it. *Generate a new code* invalidates the old one. |
| **Manage access** | *Users & access* → People | Change any person's role, department and clearance, make them HR/Admin, or deactivate them. Changes apply instantly, even to people already logged in. You cannot remove your own admin rights or deactivate yourself (lock-out protection). |
| **Add departments and roles** | *Users & access* | Type a name and press *Add*. Duplicate names are rejected. |
| **Read policies as employees see them** | *Policy library* | |

### 2.2 Employee

| Task | Where | What happens |
|---|---|---|
| **Join the company** | `/signup` → *Join with code* | Enter the code from HR plus your name, email and password. You start with **least privilege**: role *Employee*, no department, *Public* clearance. HR can then grant more. |
| **Log in / out** | `/login` | |
| **Browse permitted policies** | *Policy library* (`/library`) | Only documents you are allowed to see are listed. Restricted documents do not appear at all (opening one by URL shows "not available"). |
| **Read a policy** | Click a policy | The latest version is shown as clean text with headings. Names, emails, phone numbers and CNICs are replaced with `[PERSON]`, `[EMAIL]`, `[PHONE]`, `[CNIC]`. |

Employees cannot open any `/admin` page (they are redirected to the library), and every admin API call returns 403 for them.

---

## 3. How access works

A person can see a document only if **all** of these hold (the same rule is enforced in the library, the document API and the search index used by the future AI assistant):

1. The document belongs to the person's organisation.
2. The person's **role** is one of the document's *allowed roles*.
3. The person's **clearance** is at or above the document's *classification* (Public < Internal < Confidential < Restricted).
4. The document is **company-wide**, or belongs to the person's **department**.

HR/Admins can see every document of their own organisation.

**Example** (the demo data from the end-to-end run):

| Person | Role / Department / Clearance | Leave Policy (Internal, company-wide, all roles) | Finance Travel (Confidential, Finance, Manager+Executive) | IT Security (Restricted, Executive) |
|---|---|---|---|---|
| Ali | Employee / Engineering / Internal | ✅ | ❌ wrong department and role | ❌ |
| Sara | Manager / Finance / Confidential | ✅ | ✅ | ❌ clearance too low |
| Omar | Executive / Finance / Restricted | ✅ | ✅ | ✅ |
| New joiner | Employee / none / Public | ❌ clearance too low | ❌ | ❌ |

---

## 4. Screens

Screenshots were taken automatically by the end-to-end browser test (§8.2) against the running system with the real models.

| Screen | Screenshot |
|---|---|
| Landing page | ![](screenshots/01-landing.png) |
| Sign up (new organisation / join with code) | ![](screenshots/02-signup.png) |
| First login: welcome and empty state | ![](screenshots/03-documents-empty-welcome.png) |
| **Admin upload screen** | ![](screenshots/04-upload-filled.png) |
| Document page after uploading v2 (incremental: 2 new, 3 reused sections) | ![](screenshots/07-detail-v2-incremental.png) |
| Documents list | ![](screenshots/08-documents-list.png) |
| Users & access | ![](screenshots/09-users.png) |
| Policy library | ![](screenshots/10-library.png) |
| Policy viewer (PII replaced) | ![](screenshots/11-policy-viewer.png) |
| Mobile layout | ![](screenshots/12-mobile-documents.png) |
| Generic login error (no user enumeration) | ![](screenshots/14-login-error.png) |

---

## 5. Architecture

```mermaid
flowchart LR
    B[Browser] -- "pages + /api/* (same origin, httpOnly cookie)" --> N[Next.js 15 server]
    N -- "Authorization: Bearer JWT (internal network)" --> F[FastAPI backend]
    F --> PG[(PostgreSQL)]
    F --> Q[(Qdrant)]
    W[Ingestion worker] --> PG
    W --> Q
```

The design is **Backend-for-Frontend (BFF)**:

- The browser **never sees the JWT**. On login or signup, the Next.js route `/api/auth/[action]` calls FastAPI and stores the token in an **httpOnly, SameSite=Strict** cookie (`Secure` in production).
- All data calls go to `/api/backend/<path>`. The Next.js proxy adds `Authorization: Bearer <token>` from the cookie and **streams** request and response bodies (25 MB PDF uploads and downloads are not buffered).
- Server components validate the session with the backend (`/auth/me`) on every navigation, so expired, revoked or deactivated sessions go back to `/login`.
- Only port 3000 is published in Docker. The API, PostgreSQL and Qdrant are on the internal network.

**Stack:** Next.js 15.5 (App Router) · React 19 · TypeScript · Tailwind CSS 4. There is no UI component library: a small design system lives in `src/components/ui.tsx`, which keeps the bundle at about 103–117 kB first-load JS per page.

| Route | Who | Purpose |
|---|---|---|
| `/` | public | Landing page (logged-in users are redirected) |
| `/login`, `/signup` | public | Authentication |
| `/admin/documents` | admin | Document list |
| `/admin/documents/upload` | admin | **Upload screen** |
| `/admin/documents/[id]` | admin | Details, processing, versions, edit, sections |
| `/admin/users` | admin | Join code, departments, roles, people |
| `/library`, `/library/[id]` | everyone | Policy library and viewer |
| `/api/auth/[action]` | | login / signup / signup-organization / logout (cookie handling) |
| `/api/backend/[...path]` | | Authenticated proxy to FastAPI `/api/v1/*` |

---

## 6. Security measures

| Threat | Mitigation |
|---|---|
| Token theft via XSS | JWT kept in an **httpOnly** cookie that JavaScript cannot read; strict **Content-Security-Policy**; React escapes all output |
| CSRF | Cookie is **SameSite=Strict**, and every state-changing request must carry a matching `Origin` header (verified: a cross-site request or one without an Origin header gets 403) |
| Stolen session after logout | Logout **revokes the token id (jti) on the server** (verified: a copied cookie gets 401 after logout) |
| Password cracking | **Argon2id** hashing; password policy (≥10 chars, letter + digit, not common, not containing name or email); live strength hints |
| Account enumeration | Identical error for unknown email, wrong password and disabled account, and a dummy hash check for unknown emails so response times match |
| Brute force | Login limited per IP and per email; signup limited per IP; join codes are 12 random characters (~60 bits) and rotatable |
| Privilege escalation | Admin pages check `is_admin` on the server; the backend enforces it again; employees join with least privilege; admins cannot demote or deactivate themselves |
| Stale permissions | User re-loaded from the DB on every request, so role, clearance or deactivation changes apply instantly |
| Tenant data leaks | Tenant taken from the verified token only; other tenants' resources return 404; cross-tenant role and department ids rejected (tested) |
| Open redirect after login | `?next=` accepted only for same-site paths (`/…`, not `//…` or `/api/…`) |
| Clickjacking / MIME sniffing | `X-Frame-Options: DENY`, `frame-ancestors 'none'`, `nosniff`, `Referrer-Policy`, `Permissions-Policy`; HSTS in production |
| Path tricks in the proxy | `..`, `.` and backslash path segments rejected; only `/api/v1/*` is reachable |
| Malicious uploads | Checked in the browser (PDF signature, size), then fully re-validated by the backend (Module ii §8) |
| Accountability | Signup, login, failed login, logout, user changes, role and department creation and join-code rotation are written to the audit log, alongside all document actions |

---

## 7. Backend endpoints added for the portal

These are a baseline of Module (i). Maaz can extend them with per-company access rules, LDAP/AD sync, password reset and MFA.

| Method and path | Who | Purpose |
|---|---|---|
| `POST /api/v1/auth/signup-organization` | public | Create an organisation and its HR/Admin. Can be disabled with `ALLOW_ORG_SIGNUP=false` once the company is set up |
| `POST /api/v1/auth/signup` | public | Join an organisation with its join code |
| `POST /api/v1/auth/login` | public | Email and password → JWT (8 h, configurable) |
| `POST /api/v1/auth/logout` | user | Revoke the current token |
| `GET /api/v1/auth/me` | user | Profile with company, role and department names |
| `GET /api/v1/org` | admin | Organisation overview and join code |
| `POST /api/v1/org/join-code` | admin | Rotate the join code |
| `GET/POST /api/v1/org/departments` | user / admin | List / create departments |
| `GET/POST /api/v1/org/roles` | user / admin | List / create roles |
| `GET /api/v1/org/users`, `PATCH /api/v1/org/users/{id}` | admin | List users; change role, department, clearance, admin flag, active status |

Database changes are in migration `0002`: `companies.join_code`, `users.last_login_at`, globally unique `users.email` (stored lower-case), and the `revoked_tokens` table.

---

## 8. Testing and verification

### 8.1 Automated backend tests: 69 passed

`cd backend && .venv\Scripts\python -m pytest`

| File | Tests | Covers |
|---|---|---|
| `test_auth_org.py` (new) | 9 | Organisation signup with defaults and an Argon2id hash; employee join with least privilege; invalid and rotated join codes; duplicate email or company; weak password; password policy; login → logout → **revoked token rejected**; **generic login errors** and audit; login rate limit; admin manages departments, roles and users (changes apply to live sessions, deactivation kills the session, self-lock-out blocked); **tenant isolation** |
| `test_parsing_chunking.py` | 16 | Includes 3 new regression tests for chunking issues found through the UI (see below) |
| others (Module ii) | 44 | Unchanged |

### 8.2 End-to-end browser test

`frontend/e2e/journey.mjs` drives a real Chromium browser through the whole portal against the running backend (real Presidio and bge-small models):

landing → **sign up a new organisation** → welcome page → **upload a PDF with permissions** → watch processing until *Indexed* → inspect sections → **upload version 2** (incremental) → documents list → users and join code → library → policy viewer → **mobile layout** → **log out** → failed login shows a generic error.

Result: **passes** (the only console message is the expected 401 from the deliberately wrong password). Run it with `cd frontend && npm run e2e` while both servers are running. Screenshots are written to `frontend/e2e/screenshots/`.

### 8.3 Security checks through the website (HTTP level)

| Check | Expected | Result |
|---|---|---|
| Open `/admin/documents` without logging in | redirect to `/login?next=…` | ✅ 307 |
| Session cookie flags | httpOnly | ✅ |
| Login request from a foreign Origin | blocked | ✅ 403 |
| Upload without an Origin header (CSRF) | blocked | ✅ 403 |
| Employee opens `/admin/users` | redirected to the library | ✅ 307 |
| Employee calls the admin API | forbidden | ✅ 403 |
| Employee of company B reads a document of company A | not found | ✅ 404 |
| Reuse the session cookie after logout | rejected | ✅ 401 |
| Security headers on pages | CSP, X-Frame-Options, nosniff, Referrer-Policy | ✅ |

### 8.4 Issues found by using the UI, and fixed

Looking at the *Indexed sections* panel exposed chunking problems that the unit tests had not caught. Each is fixed and now has a regression test:

1. The tiny sub-section "2.1 Carry Forward" was merged into the *next* section ("3. Sick Leave"). It now merges back into its parent "2. Annual Leave".
2. The short but complete "3. Sick Leave" was merged into "4. Contact". Complete short sections now stay on their own; only fragments such as "Scope: All staff." are merged forward.
3. On one-page PDFs the running header ("ACME Corporation – Internal Policy") leaked into the first section. Small-print text in the page margins is now removed, and the body font size is measured outside the margins.

The UI review also found truncated dropdowns in the users table (fixed) and the auto-filled title keeping "V1" from the file name (now stripped).

Also verified: `tsc --noEmit` and `eslint .` are clean, and `next build` succeeds (12 routes).

---

## 9. How to run

**Docker-free (Windows development and demo)**, in two terminals:

```powershell
# terminal 1 - backend (see MODULE_II doc §11 for the one-time setup)
cd backend
.venv\Scripts\alembic upgrade head
.venv\Scripts\uvicorn app.main:create_app --factory --port 8000

# terminal 2 - website
cd frontend
npm install
copy .env.example .env.local      # BACKEND_URL=http://127.0.0.1:8000
npm run dev                       # http://localhost:3000   (or: npm run build && npm start)
```

Open http://localhost:3000, click **Get started**, and create your organisation.

**Docker (all services):** `docker compose up -d --build`, then open http://localhost:3000. Only port 3000 is exposed. In production put a TLS reverse proxy in front of it. For a plain-HTTP demo on a LAN IP, set `COOKIE_SECURE=false` on the `web` service; otherwise the browser drops the HTTPS-only session cookie and login appears to do nothing.

---

## 10. Known limitations and what still needs to be implemented

**Next portal features (depend on the other modules)**

1. **AI Assistant chat page** (Module vi + iii): ask questions, cited answers, open-conflict flags.
2. **Conflict Dashboard** (Module v + iv): side-by-side passages and the keep / merge / dismiss / escalate workflow.
3. **Policy Impact Preview** (UC-09): upload a draft, see likely conflicts before publishing.
4. **Analytics and knowledge gaps** (UC-10) and an **audit-log viewer** (UC-11). The audit data is already recorded; only the screen is missing.

**Authentication improvements (Module i, Maaz)**

5. Password reset by email, change password, and optional MFA.
6. Per-company **AccessRule** table (role × department → minimum clearance) and LDAP/Active Directory sync, as described in the proposal.
7. Refresh tokens (sessions currently last 8 h, `ACCESS_TOKEN_EXPIRE_MINUTES`) and a periodic clean-up of expired `revoked_tokens` rows.
8. Deleting or renaming departments and roles (only creation is supported).

**Quality**

9. A nonce-based CSP to remove `'unsafe-inline'` for scripts.
10. A dark theme and full accessibility audit (keyboard focus and ARIA labels exist; a screen-reader test is still to do).
11. Run the e2e test in CI (GitHub Actions with the Docker stack).
12. The rate limiter is per process; use nginx `limit_req` or Redis when running several replicas.

---

## 11. Source file map

```
frontend/
├── Dockerfile, .env.example, next.config.ts (security headers, standalone build)
├── e2e/journey.mjs                       end-to-end browser test (Playwright)
└── src/
    ├── middleware.ts                     fast route guard (cookie presence)
    ├── lib/
    │   ├── server.ts                     session cookie, backend fetch, getMe() (server-only)
    │   ├── csrf.ts                       Origin check
    │   ├── api.ts                        browser API client, upload with progress
    │   ├── hooks.ts                      useApi, usePolling, useOrgRefs
    │   ├── nav.ts                        safe ?next= redirects
    │   └── types.ts                      types mirroring the backend schemas
    ├── components/
    │   ├── ui.tsx                        design system (buttons, fields, cards, badges…)
    │   ├── app-shell.tsx                 sidebar, mobile drawer, logout
    │   ├── file-drop.tsx                 drag-and-drop PDF picker, progress bar
    │   ├── permission-fields.tsx         classification / department / role pickers
    │   ├── pipeline.tsx                  ingestion stepper and statistics
    │   └── logo.tsx
    └── app/
        ├── page.tsx                      landing
        ├── (auth)/login, (auth)/signup   authentication pages
        ├── (portal)/layout.tsx           session check + app shell
        ├── (portal)/admin/…              documents, upload, detail, users (admin only)
        ├── (portal)/library/…            policy library and viewer
        └── api/auth/[action], api/backend/[...path]   BFF routes
backend/  (additions for the portal)
├── app/api/routes/auth.py                auth and organisation endpoints
├── app/services/auth.py                  signup, login, logout, user and org management
├── app/core/passwords.py                 Argon2id + password policy
├── app/schemas/auth.py
├── alembic/versions/…0002…               join code, revoked tokens, unique email
└── tests/test_auth_org.py
```
