# Production Architecture

---

## Shape

```
Browser
  │
  ├── Static site (React 19 + Vite)              Render static site
  │
  └── API (FastAPI + SQLAlchemy 2.0 async)       Render web service
        │
        ├── PostgreSQL 16                        job queue + all records
        ├── Cloudflare R2                        private object storage
        ├── Groq                                 transcription + summarisation
        └── Inline worker (same process)         see "Worker" below
```

There is no Redis, no separate queue broker and no message bus. The job queue is a
PostgreSQL table with claims, attempts, backoff and heartbeats. That is a deliberate
choice, not an omission: a school platform at this scale does not need another moving part
to operate and pay for, and §15 explicitly warns against introducing Redis for
architectural appearance.

---

## Worker

`workers/runner.py` is a standalone worker process, and `INLINE_WORKER_ENABLED` runs the
same loop inside the API process instead.

**The live deployment uses the inline worker**, because a dedicated Render background
worker is a paid service. This is the right trade for a demo, with one consequence worth
stating: a free Render web service **sleeps when idle**, so processing pauses until the URL
is hit again. Nothing is lost — jobs are rows in PostgreSQL with `attempts`,
`next_attempt_at` and `locked_at`, so they resume exactly where they stopped. They are
simply late.

Retention sweeps run on their own interval beside the job loop, so a long sweep cannot
delay job processing and a failing sweep cannot stop it.

---

## Request path

1. `correlation_middleware` assigns or echoes `X-Correlation-ID` and records duration
2. CORS, restricted to `CORS_ORIGINS` (wildcard refused in production)
3. `SlowAPIMiddleware` applies IP rate limits
4. Bearer token decoded; `is_active` re-checked on **every** request
5. Tenant resolved from the token's claim, verified against a **live active membership**
6. Permission checked via `require_permission(...)`
7. Handler receives a `TenantSession` already bound to one organization

Steps 5–7 are what make isolation structural. A handler written against a `TenantSession`
cannot read another tenant's row, because no method on that class returns one.

---

## Tenancy

Shared schema with `tenant_id` on every tenant-owned row. Full reasoning in
`MULTI_TENANT_ARCHITECTURE.md`; table-level detail in `DATABASE_DESIGN.md`.

Three enforcement layers, two of which are live:

| Layer | Status |
|---|---|
| `TenantSession` — routers cannot bypass it | ✅ All 11 routers converted |
| Static CI guard — a new unscoped query fails the build | ✅ Live, ratcheting baseline |
| PostgreSQL row-level security | ⬜ Deferred until pool-context handling is proven |

---

## Storage

Private R2 buckets, no public URLs, signed GETs clamped to 60–900 seconds.

New objects follow the §9 layout:

```
tenant/{tenant_id}/interviews/{interview_id}/recordings/{uuid}-{filename}
```

The prefix organises the bucket and makes a mis-scoped object obvious in a listing. It is
**not** authorization — every read still passes backend checks. Objects written before
this change keep their old keys and keep working, because `storage_key` is stored per row.

**On Render's free tier, local storage is not an option.** The filesystem is ephemeral, so
`STORAGE_PROVIDER=local` would lose every recording on each deploy, restart or idle
spin-down. R2's free tier (10 GB, 1M writes, 10M reads, zero egress) covers a demo many
times over, which makes it both the safer and the cheaper choice.

---

## AI

| Stage | Provider | Model |
|---|---|---|
| Transcription | Groq | `whisper-large-v3` |
| Summarisation | Groq | `openai/gpt-oss-120b` |
| Form extraction | Groq | `openai/gpt-oss-120b` |

All three are Groq **production tier**. A test refuses any preview-tier model, because
Groq's own documentation says preview models may be discontinued at short notice — and the
form-extraction path previously ran on one.

**AI never decides anything.** Providers raise rather than returning fabricated content
when unavailable; `deterministic-test` providers are rejected unless `ENVIRONMENT=test`;
every summary stores its provider, model and prompt version. A failed AI stage leaves the
recording and interview intact and the job retryable.

**Urdu and mixed Urdu-English transcription quality is unmeasured.** §10 forbids claiming
it without evaluating representative audio, and no authorised recordings have been
supplied. This is a stated gap, not an assumption of success.

---

## Observability

Structured JSON logs with correlation IDs, Prometheus counters and histograms at
`/metrics`, and three health endpoints:

| Endpoint | Checks |
|---|---|
| `/health/live` | Process is alive |
| `/health/ready` | Database and storage reachable |
| `/health/ai` | Provider configuration, without a billable call |

**No alert rules are committed.** The metrics exist; nothing watches them.

---

## Known architectural gaps

| Gap | Impact |
|---|---|
| No `render.yaml` | Service configuration lives only in the dashboard: unreviewable, unreproducible |
| No health-check path configured on Render | Render cannot tell a wedged instance from a healthy one, though `/health/ready` exists |
| Frontend ships one 802 kB bundle | Slow first load on a school connection. Needs route-level code splitting |
| `workers/processor.py` is 980 lines | Hard to reason about; should be split per job type |
| No notification system | None of the 13 events in §14 exist |
| 7 of 14 frontend navigation areas missing | Calendar, Review Center, Reports, Branch Management, Notifications, Audit History, Billing |
