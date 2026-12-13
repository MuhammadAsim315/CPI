# Corporate Policy Intelligence

Automated conflict detection with a permission-aware secure assistant (FYP: Muhammad Asim and Maaz Tahir, supervised by Ms Mehwish Mukhtar).

| Module | Owner | Status | Docs |
|---|---|---|---|
| (i) Authentication and Permission Management | Maaz Tahir | **baseline built** (signup, login, logout, user/role/department admin) so the portal works; to be extended | [docs/WEB_PORTAL.md](docs/WEB_PORTAL.md) §7 |
| (ii) Document Management and Ingestion | Muhammad Asim | **implemented, 69 backend tests passing** | [docs/MODULE_II_DOCUMENT_INGESTION.md](docs/MODULE_II_DOCUMENT_INGESTION.md) |
| (iii) Permission-Aware RAG Pipeline | shared | not started; payload contract ready (Module ii doc §6.1) | |
| (iv) Policy Conflict Detection Engine | Maaz Tahir | not started; event contract ready (Module ii doc §6.2) | |
| (v) HR/Admin Portal | frontend: Asim, analytics: Maaz | **document management + users & access screens done**; conflict dashboard / analytics pending | [docs/WEB_PORTAL.md](docs/WEB_PORTAL.md) |
| (vi) Employee Portal and AI Assistant | Muhammad Asim | **policy library done**; AI assistant pending | [docs/WEB_PORTAL.md](docs/WEB_PORTAL.md) |

## Quick start (Windows, no Docker)

```powershell
# backend (first time: see docs/MODULE_II_DOCUMENT_INGESTION.md section 11)
cd backend; .venv\Scripts\alembic upgrade head; .venv\Scripts\uvicorn app.main:create_app --factory --port 8000
# website (second terminal)
cd frontend; npm install; copy .env.example .env.local; npm run dev
```

Open http://localhost:3000 → **Get started** → create your organisation → upload a policy PDF.

## Deploying the website on Vercel

Vercel hosts only the website (`frontend/`, set **Root Directory = `frontend`**). The backend keeps running on the laptop behind an HTTPS tunnel.
Vercel environment variables: `BACKEND_URL` (tunnel URL), `BACKEND_API_KEY` (= `INTERNAL_API_KEY` in `backend/.env`), `NEXT_PUBLIC_MAX_UPLOAD_MB=4`.
Full step-by-step guide: `docs/DEPLOY_VERCEL.md`.
