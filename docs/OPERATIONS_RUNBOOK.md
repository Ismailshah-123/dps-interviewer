# Operations Runbook

Day-to-day operational tasks. For incidents see `DISASTER_RECOVERY_PLAN.md`.

---

## Daily health check

```bash
curl -fsS https://dps-interviewer-6.onrender.com/api/v1/health/live
curl -fsS https://dps-interviewer-6.onrender.com/api/v1/health/ready   # DB + storage
curl -fsS https://dps-interviewer-6.onrender.com/api/v1/health/ai      # providers, no billable call
```

A free-tier service sleeps when idle, so the first call after a quiet period may take
30–60 seconds. That is a cold start, not an outage.

---

## Common tasks

### Check job queue health

```
GET /api/v1/admin/jobs?status=queued
GET /api/v1/admin/jobs?status=failed
```

A growing `queued` count with nothing moving means the worker is asleep (free tier, normal)
or wedged. Jobs are durable rows; they are late, not lost.

### Retry a failed job

```
POST /api/v1/admin/jobs/{job_id}/retry
```

Idempotent. The `idempotency_key` prevents a duplicate from being created.

### Cancel a stuck job

```
POST /api/v1/processing/jobs/{job_id}/cancel
```

### Run a retention sweep

```
POST /api/v1/admin/retention/purge?dry_run=true     # ALWAYS do this first
POST /api/v1/admin/retention/purge?dry_run=false
```

`dry_run` defaults to `true` deliberately. The report names, per entity, how many were
deleted, how many were already missing, how many were skipped under legal hold, and any
failures with the stage they failed at. **Read the dry-run report before running for real.**

### Place an interview under legal hold

Set `legal_hold = true` and `legal_hold_reason` on the interview. It is then exempt from
every retention sweep regardless of the window. There is no API endpoint for this yet —
it is a direct database update.

### Check storage integrity

```
GET /api/v1/admin/storage/health
```

Reports provider connectivity, exact row counts, and objects referenced by a row but
missing from the bucket.

### Invite staff

```
POST /api/v1/organizations/me/invitations   {"email": "...", "role": "principal"}
```

The response contains the token **once**. There is no way to retrieve it again — reissue
by revoking and inviting afresh. Deliver it out of band; it is a credential.

### Onboard a school

```
POST /api/v1/organizations   (super_admin only)
```

Creates organization, school, branch, trial subscription and first administrator as one
unit. Verify by logging in as that administrator and calling `/organizations/me`.

---

## Reading the logs

Structured JSON. The fields that matter:

| Field | Use |
|---|---|
| `correlation_id` | Follow one request across frontend, backend and worker |
| `event` | Machine-readable event name, e.g. `retention.sweep_completed` |
| `path`, `status`, `duration_ms` | Request-level triage |

Events worth alerting on, none of which currently have alerts:

```
request.unhandled_exception      a 500 reached a user
security.rate_limit_exceeded     sustained = an attack, isolated = a confused client
retention.object_delete_failed    storage refused a deletion; the row was kept
retention.sweep_skipped_locked    another runner held the lock (expected with 2+ workers)
worker.iteration_failed          the job loop raised
tenancy.organization_created      a new tenant exists
```

---

## Things that look like problems and are not

| Observation | Explanation |
|---|---|
| First request takes 30–60 s | Free-tier cold start |
| Jobs queued while nobody is using the app | Inline worker sleeps with the service; they resume on the next request |
| Doubled Alembic log lines | A duplicated log handler. Cosmetic |
| `already_missing` in a retention report | The object was gone before the sweep. Expected after a restore or a manual deletion |
| 429 on login during load testing | Rate limiting working. Set `RATE_LIMIT_ENABLED=false` for the test |

---

## Things that are problems

| Observation | Action |
|---|---|
| `/health/ready` failing | `DISASTER_RECOVERY_PLAN.md` scenario 1 or 2 |
| `queued` jobs growing while the service is awake | Worker wedged; check `worker.iteration_failed` |
| Any `retention.object_delete_failed` | Storage is refusing deletions. Rows are being kept, so no data is lost, but retention is not being enforced |
| A 500 on `/admin/storage/health` | Was a real bug once (a SQLAlchemy truthiness error). Check the correlation ID in logs |
