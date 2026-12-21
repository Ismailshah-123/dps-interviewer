# Disaster Recovery Plan

> **⚠️ Untested.** No part of this plan has been exercised. It is written to be followed,
> not to be relied upon as proven. See `BACKUP_AND_RESTORE.md` for the backup position,
> which is currently **no backups at all**.

---

## Current live incident

**The production backend has been down since at least 17 December 2026.** This is not
hypothetical — it is the state as of this document's date.

- **Symptom:** `dps-interviewer-6` crash-loops. `socket.gaierror: [Errno -2] Name or service not known` in `asyncpg`
- **Cause:** the free Render PostgreSQL expired and was deleted; `DATABASE_URL` points at a host that no longer resolves
- **Blocker:** the one free-database slot is held by `agrios-db`, a different project, which itself expires 25 December 2026
- **Data loss:** unknown. The database is gone, so its contents cannot be assessed

Recovery requires a database decision first — see `BACKUP_AND_RESTORE.md`.

---

## Scenarios

### 1. Database lost or unreachable

**Detect:** `/health/ready` fails; logs show `asyncpg` connection or DNS errors.

1. Confirm whether the instance exists at all (expiry, deletion, or merely unreachable).
2. If it exists: check the provider's status, then connection limits — the free tier is
   easily exhausted by a restart loop holding connections.
3. If it is gone: provision a new instance, set `DATABASE_URL`, run
   `alembic upgrade head`, then restore from backup if one exists.
4. On a fresh database with no backup, the first boot seeds the default organization and
   administrator, so the platform is usable but **empty**. Say so explicitly to the school
   rather than letting an empty system look like a working one.

### 2. Object storage lost or unreachable

**Detect:** `/health/ready` reports storage error; uploads fail with 5xx.

1. **Do not mark uploads complete.** The upload path already refuses to.
2. Check R2 credentials and bucket existence. Note the config reads `R2_ENDPOINT_URL`, and
   the live service has a stray `R2_ENDPOINT` that does nothing.
3. Interviews already recorded in the browser but not yet uploaded are **lost** — there is
   no client-side persistence. This is a real gap.

### 3. Worker not processing

**Detect:** `processing_jobs` rows stay `queued`; `/api/v1/processing/{id}` shows no progress.

1. On the free tier this is usually **expected**: the service sleeps when idle and the
   inline worker sleeps with it. Hitting the URL wakes it.
2. Jobs are durable rows, so nothing is lost. Confirm `attempts < max_attempts` and
   `next_attempt_at` is not far in the future.
3. If genuinely stuck: `POST /api/v1/admin/jobs/{job_id}/retry`.

### 4. AI provider outage

Already handled in code: the recording and interview are preserved, processing is marked
failed, and retry is available. No manual step beyond retrying once Groq recovers.

### 5. Accidental deletion by the retention worker

**Prevention first:** the scheduler is **disabled by default**, and a disabled scheduler
runs as a dry run. `legal_hold` exempts an interview from every sweep.

If a sweep deleted something it should not have:

1. Stop the worker. Set `RETENTION_SCHEDULER_ENABLED=false`.
2. Query `audit_events` for `recording.retention_deleted`,
   `transcript.retention_deleted`, `document.retention_deleted` — each records the storage
   key, tenant and window applied.
3. Restore from backup if one exists. **Objects deleted from R2 are not recoverable
   without bucket versioning, which is not configured.**

### 6. Compromised credentials

1. Rotate `SECRET_KEY`. **This logs out every user** — there is no key rotation window
   (finding SEC-4).
2. Revoke refresh sessions: `UPDATE refresh_sessions SET revoked_at = now() WHERE revoked_at IS NULL;`
3. Rotate `GROQ_API_KEY` and the R2 keys.
4. Review `audit_events` and `login_attempts` for the affected period. Audit rows cannot
   have been altered — they are append-only at the database level.

---

## Rollback

```bash
# 1. Identify the currently deployed commit (Render dashboard, or /api/v1/meta).
# 2. Check whether the rollback crosses a migration boundary.
cd backend && .venv/bin/alembic history | head
# 3. If it does, downgrade FIRST, then deploy. Every migration in this repo is reversible
#    EXCEPT the phase 4 contract migration, which has not been run.
.venv/bin/alembic downgrade <target_revision>
# 4. Redeploy the target commit.
# 5. Verify: /health/live, /health/ready, then a login and one interview read.
```

A rollback across `c1d2e3f40002` (the tenancy backfill) clears `tenant_id` on every row
but **preserves all institutional data** — that is asserted by a test.

---

## Contacts and decisions needed

| Decision | Owner |
|---|---|
| Which database provider, and whether to pay | School / project owner |
| Retention windows (spec says ~1 week recordings, ~2–3 months reports; the code default is 365 days) | School administrator |
| Whether to enable the retention scheduler | School administrator |
| RPO/RTO sign-off | School administrator |

---

## First drill, when there is something to drill

1. Take a `pg_dump` of production.
2. Restore into a scratch database following `BACKUP_AND_RESTORE.md`.
3. Point a local API at it and complete one interview journey end to end.
4. Record the elapsed time here as the measured RTO, replacing the proposed 4 hours.
5. Repeat quarterly.
