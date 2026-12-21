# Deployment Guide

**Current deployment:** Render, free tier, Oregon.

| Service | ID | Type | Plan |
|---|---|---|---|
| `dps-interviewer-7` | `srv-dbm0ni59fdbs73bfo770` | static site | free |
| `dps-interviewer-6` | `srv-dblp8ku417fc73b500b0` | web service | free |
| Database | — | **none** | expired and deleted |
| Background worker | — | **none by design** | runs inline (`INLINE_WORKER_ENABLED`) |

> There are also **8 abandoned services** (`dps-interviewer` through `dps-interviewer-5`)
> consuming shared free instance hours. They should be deleted.

---

## Backend service

```
Root directory  backend/
Build           pip install poetry && poetry install --only main --no-root
Start           poetry run alembic upgrade head && poetry run uvicorn app.main:app --host 0.0.0.0 --port $PORT
Health check    /api/v1/health/ready        ← NOT CURRENTLY SET. It should be.
```

Running `alembic upgrade head` in the start command means every deploy migrates before
serving. That is correct for this scale, with one consequence: a failing migration takes
the service down rather than serving an old schema. Given the alternative is serving
against a schema the code does not expect, that is the right failure.

## Frontend service

```
Root directory  frontend/
Build           npm ci && npm run build
Publish         dist
Rewrite         /*  →  /index.html   (SPA routing)
```

`VITE_API_BASE_URL` must point at the backend service URL.

---

## Required environment

Full reference, generated from the code, in `ENVIRONMENT_VARIABLES.md`. The minimum a
production boot needs:

```
ENVIRONMENT=production
SECRET_KEY=<32+ random characters>
DATABASE_URL=postgresql+asyncpg://...
AUTO_CREATE_SCHEMA=false
EXPOSE_DEMO_RESET_TOKEN=false
DEFAULT_ADMIN_PASSWORD=<not the default>
CORS_ORIGINS=https://dps-interviewer-7.onrender.com
STORAGE_PROVIDER=r2
R2_ACCOUNT_ID=... R2_ACCESS_KEY_ID=... R2_SECRET_ACCESS_KEY=... R2_BUCKET_NAME=...
GROQ_API_KEY=...
TRANSCRIPTION_PROVIDER=groq SUMMARIZATION_PROVIDER=groq FORM_EXTRACTION_PROVIDER=groq
INLINE_WORKER_ENABLED=true
```

The application **refuses to start** in production if `AUTO_CREATE_SCHEMA` is true,
`EXPOSE_DEMO_RESET_TOKEN` is true, the admin password is still the default, the database
is SQLite, CORS contains `*`, or a Groq provider is selected without a key. Failing to
boot is the intended behaviour — it is louder than running unsafely.

### Note: `R2_ENDPOINT` vs `R2_ENDPOINT_URL`

The live service sets `R2_ENDPOINT`. The code reads `R2_ENDPOINT_URL`. The stray variable
does nothing, and R2 works only because the code falls back to
`https://<account-id>.r2.cloudflarestorage.com`, which is correct. Delete the stray one.

---

## Pre-deployment checklist (§26)

Before any production change:

- [ ] Current deployed commit identified
- [ ] Database backup exists **and has been restored at least once** (see `BACKUP_AND_RESTORE.md` — currently neither is true)
- [ ] Migration compatibility checked: `alembic history`, and whether the change is reversible
- [ ] Environment configuration confirmed against `ENVIRONMENT_VARIABLES.md`
- [ ] Rollback target chosen, and whether it crosses a migration boundary
- [ ] `/health/live` and `/health/ready` verified **after** deploy, not assumed

Never change Render configuration or trigger a deployment without explicit authorization.
Never claim a deployment succeeded without observing its completion and health.

---

## Infrastructure as code

**There is no `render.yaml`.** Service configuration exists only in the dashboard, so it
cannot be reviewed in a pull request or reproduced in a second environment. `docker-compose.yml`
is a local-development artifact and does not describe production.

Committing a blueprint is the single highest-value deployment improvement outstanding.
