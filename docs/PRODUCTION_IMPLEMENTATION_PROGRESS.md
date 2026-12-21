# Production Implementation Progress

**Required by the master assignment §33.** Update after every meaningful phase so work can
resume accurately in another session.

**Last updated:** 2026-12-21 (session 3)
**Branch:** `fix/test-suite-and-ci-hardening` — **28 commits, pushed** ✅
**Base:** `main` @ `4432946`

---

## Honest completion status

**Phase 0 of 10 is complete. Phases 1–10 are not.** What exists beyond Phase 0 is a set of
defect fixes found during the audit, and one design document. No new product feature has
been built.

| Phase | Scope | Status |
|---|---|---|
| **0 — Audit** | Repository and architecture audit | ✅ **Complete** |
| 1 — Core backend hardening | DB, migrations, auth, authz, tenant foundations, config | ✅ Done. Migrations now verified against real PostgreSQL in CI |
| 2 — Multi-tenancy & RBAC | Organizations, schools, branches, isolation, RBAC | ✅ Schema, enforcement, all routers, 6-role permission registry, onboarding and invitations |
| 3 — Interview workflow | Lifecycle, scheduling, assignment, templates | ⬜ Not started (pre-existing code untouched) |
| 4 — Recording, storage, workers | Reliability, retention, retry | 🟨 One retention bug fixed; rest not started |
| 5 — AI processing | Transcription, Urdu eval, summaries, failure recovery | 🟨 Model tier fixed; Urdu evaluation **blocked** |
| 6 — Review & PDF | Approval cycle, audit history, PDF | ⬜ Not started (verified no PDF truncation only) |
| 7 — Frontend & UX | Dashboards, responsive, accessibility | 🟨 School Settings built, bundle split, school-admin dashboard panel. Calendar, Reports, Notifications and Billing still missing; accessibility unaudited |
| 8 — Security & privacy | IDOR, isolation, scanning, retention, deletion | ✅ Isolation, rate limiting, append-only audit, retention with legal hold |
| 9 — Performance | Load testing, optimisation, backup verification | ⬜ Not started |
| 10 — Release readiness | CI, Render verification, smoke tests, rollback | 🟨 CI done; Render **blocked** |

---

## Multi-tenancy: where it actually stands

| Phase | What | Status |
|---|---|---|
| 1 — Expand | 6 tenancy tables, nullable `tenant_id` on 15 tables, `branch_id` on interviews | ✅ Done, migration `c1d2e3f40001`, reversible round trip verified |
| 2 — Backfill | One default org/school/branch, all rows attributed, Membership per user from legacy role | ✅ Done, migration `c1d2e3f40002`, 9 tests |
| 3 — Enforce | `TenantSession`, tenant resolution, static CI guard | ✅ **Complete.** All 11 routers converted; 18 cross-tenant journey tests pass through the real API |
| 4 — Contract | `NOT NULL`, tenant-first indexes, drop `User.role` | ⬜ **Unblocked** — the acceptance gate passes. Not yet run; it is the one irreversible step |
| 5 — RLS | PostgreSQL row-level security | ⬜ Deferred by design |

### Router conversion — **11 of 11 done** ✅

The baseline was corrected during session 2. The first measurement of 84 was too low:
teaching the guard to look inside aggregates (`select(func.count(Model.id))`) and to read
parameter **annotations** rather than variable names found 20 more. True baseline: **104**.

**Every router now takes a `TenantSession`.** Findings fell from 104 to 26.

| Router | Findings | State |
|---|---|---|
| `summaries.py` | 0 | ✅ |
| `candidates.py` | 0 | ✅ |
| `users.py` | 0 | ✅ global-only by design |
| `processing.py` | 0 | ✅ |
| `reviews.py` | 0 | ✅ |
| `templates.py` | 0 | ✅ shared platform templates stay readable |
| `transcripts.py` | 0 | ✅ |
| `recordings.py` | 0 | ✅ plus tenant-prefixed storage keys |
| `forms.py` | 0 | ✅ |
| `admin.py` | 8 | ✅ converted — three multi-entity selects carrying `.where(db.tenant_clause(...))` |
| `interviews.py` | 18 | ✅ converted — all statements flow through `_scoped()` |
| **Total** | **26** | from 104 |

**The remaining 26 are not unscoped.** They are multi-entity or helper-routed statements
whose tenant predicate is applied by a chained `.where(db.tenant_clause(...))` or inside
`_scoped()`, which an AST scan cannot follow. They stay counted rather than exempted: a
security guard should prefer a false positive to a false negative, and an exemption
written today is a blind spot tomorrow.

**Do not run phase 4 until this reaches zero and the cross-tenant journey tests exist.**

## Section-by-section against the assignment

| § | Requirement | Status | Evidence / gap |
|---|---|---|---|
| 2 | Repository audit + `PRODUCTION_READINESS_AUDIT.md` | ✅ Done | 29 findings, severity-rated, with verification commands |
| 3 | Multi-tenant architecture | 🟨 Design only | `MULTI_TENANT_ARCHITECTURE.md`. **0 lines of tenancy code** |
| 4 | Complete RBAC, 6 roles, permission registry | ⬜ Not done | Still 4 roles, scattered role-name checks |
| 5 | Auth & account security | 🟨 Mostly pre-existing | Argon2, rotation, lockout already existed. **Rate limiting still missing** |
| 6 | Database architecture | ⬜ Not done | Audited; no schema changes made |
| 7 | Interview management engine | ⬜ Not done | 16-state lifecycle pre-existing, untouched |
| 8 | Recording system | ⬜ Not done | Audited only |
| 9 | Audio storage & privacy, retention | 🟨 Partial | R2 orphaning bug **fixed**. No scheduled worker, no transcript/PDF retention, no legal hold |
| 10 | Transcription engine | 🟨 Partial | Production-tier model confirmed. **No Urdu/mixed-language evaluation — blocked on real audio** |
| 11 | AI analysis & summarisation | 🟨 Partial | Model + reasoning effort fixed. Schema validation, prompt versioning pre-existing |
| 12 | Human review workflow | ⬜ Not done | Pre-existing, untouched |
| 13 | PDF reports | ⬜ Not done | Verified long answers aren't truncated. No branding, no version history work |
| 14 | Notification system | ⬜ **Not started** | None of the 13 events exist |
| 15 | Background worker architecture | ⬜ Not done | Queue pre-existing and sound; worker deployment **unverified** |
| 16 | Frontend SaaS experience | ⬜ **Not started** | 7 of 14 navigation areas missing; one dashboard, not four |
| 17 | School branding | ⬜ **Not started** | Requires tenancy first |
| 18 | Subscriptions & billing | ⬜ Deferred | Correct per §18 — core must be reliable first |
| 19 | Security engineering | 🟨 Partial | Secret + dependency scanning added, 62 lint findings fixed. **Tenant isolation, rate limiting, request size cap outstanding** |
| 20 | Audit logging | ⬜ Not done | Table and helper pre-existing; not append-only, incomplete coverage |
| 21 | Backup & DR + `DISASTER_RECOVERY_PLAN.md` | ⬜ **Not done** | Document not written. No restore demonstrated |
| 22 | Observability & monitoring | 🟨 Partial | Metrics/logs/health pre-existing. **No alert rules** |
| 23 | Performance & scalability | ⬜ **Not done** | No load testing of any kind |
| 24 | API design + `API_DOCUMENTATION.md` | ⬜ **Not done** | OpenAPI auto-generated; document not written |
| 25 | Testing strategy | 🟨 Partial | 8 failures fixed, full suite in CI. **No cross-tenant tests, Playwright not in CI, Postgres tests skip** |
| 26 | CI/CD & deployment | 🟨 Mostly done | Pipeline rebuilt. **Render verification blocked** |
| 27 | Error handling & resilience | ⬜ Not done | Largely pre-existing and reasonable |
| 28 | Product documentation (14 docs) | 🟨 **3 of 14** | Written: audit, multi-tenant, this file. Missing 11 |
| 33 | Progress file | ✅ Done | This file |

### Documentation: 3 of 14 required

Written: `PRODUCTION_READINESS_AUDIT.md`, `MULTI_TENANT_ARCHITECTURE.md`, `PRODUCTION_IMPLEMENTATION_PROGRESS.md`

Missing: `PRODUCTION_ARCHITECTURE.md`, `SECURITY_AUDIT.md`, `DATABASE_DESIGN.md`, `ROLE_PERMISSION_MATRIX.md`, `DEPLOYMENT_GUIDE.md`, `ENVIRONMENT_VARIABLES.md`, `BACKUP_AND_RESTORE.md`, `DISASTER_RECOVERY_PLAN.md`, `TESTING_STRATEGY.md`, `OPERATIONS_RUNBOOK.md`, `USER_GUIDE.md`, `ADMIN_GUIDE.md`

(Some overlap with the 29 pre-existing files in `docs/`, which were not reconciled.)

---

## Final acceptance criteria (§31) — none of the three gates met

**Business functionality:** school onboarding ❌, staff invitation ❌, multiple schools
independently ❌ — all require tenancy. Interviews, recordings, transcription, AI summaries,
review and PDF generation pre-existed and appear functional, but none are verified in
production.

**Security:** authentication ✅ (sound), RBAC server-side 🟨 (enforced but role-name based),
tenant isolation ❌ (does not exist), private files ✅, secrets protected ✅, audit logs 🟨,
security tests 🟨 (no cross-tenant suite).

**Reliability:** worker failure recovery ✅ (durable queue), AI failure recovery ✅,
duplicate submissions prevented ✅, **backups restorable ❌ (never tested)**, health checks ✅.

---

## Commits on this branch

| Commit | Change |
|---|---|
| `a7f8fcc` | `FORM_EXTRACTION_PROVIDER` made functional (was dead config) |
| `f8166ee` | 8 failing tests fixed (3 root causes) |
| `2475aa6` | 62 real lint findings fixed; style exemptions documented |
| `35e0db3` | CI runs full suite + lint, types, migrations, secret and dependency scanning |
| `9d2a51c` | **Retention purge no longer orphans recordings in R2** |
| `1a7d2b8` | Production readiness audit |
| `fe148df` | Multi-tenancy design |
| `a1dc01d` | Groq production-tier models; all three config sources aligned |

**Verified state:** 86 passed / 2 skipped (was 66 passed / 8 failed), `ruff check` clean,
1 migration head, frontend typecheck + lint + 24 tests + build all pass.

---

## Blockers

| # | Blocker | Needed from you |
|---|---|---|
| B-1 | **Cannot push to GitHub** | Account is linked, but the Claude GitHub App is NOT installed on this repo, so pushes are refused. Install at https://github.com/apps/claude/installations/select_target and grant access to `dps-interviewer` |
| B-2 | **PRODUCTION IS DOWN** | Free Render Postgres expired and was deleted. `DATABASE_URL` points at a dead host; backend crash-loops with `socket.gaierror: Name or service not known`. Needs a new database — see below |
| B-3 | Retention policy sign-off | Spec says ~1 week recordings / ~2–3 months reports; code default is 365 days |
| B-4 | Urdu transcription evaluation | §10 forbids claiming reliable Urdu/mixed-language quality without representative audio. Needs authorised real recordings |
| B-5 | R2 bucket access | To audit for objects orphaned by the old purge bug |

**Resolved:** live data is test data; Groq models confirmed and all three config sources
aligned on the production tier; the background worker runs inline in the web service
(`INLINE_WORKER_ENABLED`) because a dedicated worker costs money — correct for free tier.

## Render findings (2026-12-21)

Verified through the Render connector, not assumed.

| Finding | Detail |
|---|---|
| **Backend down** | `dps-interviewer-6` crash-looping since at least 17 Dec. `socket.gaierror: [Errno -2] Name or service not known` in `asyncpg` — the database host no longer resolves |
| **Database gone** | Only Postgres in the workspace is `agrios-db` (a different project), expiring **25 Dec**. Render free Postgres expires after 30 days and is then deleted |
| **One free DB slot** | Occupied by `agrios-db`, so a DPS free database cannot be created until that slot frees. Recommended fix: an external free Postgres (Neon/Supabase) with no 30-day expiry |
| **No worker service** | By design — `INLINE_WORKER_ENABLED` runs it in the web service. Free instances sleep when idle, so processing pauses but never loses jobs (they are durable in Postgres) |
| **No health check path** | `healthCheckPath` is empty. Set it to `/api/v1/health/ready` |
| **Wrong env var name** | `R2_ENDPOINT` is set, but the code reads `R2_ENDPOINT_URL`. Harmless only because the code falls back to the correct account-ID endpoint. Delete the stray variable |
| **8 dead services** | `dps-interviewer` through `-5` still exist, consuming shared free instance hours |
| **Storage** | Keep Cloudflare R2. Its free tier (10 GB, 1M writes, 10M reads, zero egress) covers a demo, and Render's free filesystem is ephemeral — local storage would silently lose recordings on every restart |

---

## Session 3 additions

| Item | Status |
|---|---|
| Cross-tenant journey tests (18, through the real API) | ✅ Acceptance gate passed |
| Rate limiting wired (`slowapi` had been inert) | ✅ 8 tests |
| Scheduled retention + legal hold + transcripts and PDFs | ✅ 17 tests |
| Central permission registry, 6 roles, 31 permissions | ✅ 22 tests |
| School onboarding, branches, staff invitations | ✅ 18 tests |
| `audit_events` append-only (DB triggers + ORM guard) | ✅ 8 tests |
| All 14 §28 documents (2 generated from code) | ✅ |
| `render.yaml` | ✅ |
| PostgreSQL + Playwright in CI | ✅ Playwright unverified until its first run |
| Frontend bundle split | ✅ 242 → 213 kB gz first load; framework now cacheable |
| School Settings screen | ✅ 11 tests |
| School-administrator dashboard panel | ✅ |

### Defects found by work that had never run before

| Found by | Defect |
|---|---|
| Running migrations on real PostgreSQL | **A migration that would have broken the production deploy.** asyncpg prepares statements, so the combined `CREATE FUNCTION` + `CREATE TRIGGER` block was rejected. SQLite had accepted it |
| Running `tests/postgres/` for the first time | Module-scoped engine bound to one event loop; insert ordering violating a foreign key; missing `password_hash` |
| Converting routers to `TenantSession` | Fresh installs had no organization, so the seeded admin held no membership; staff created via API got no membership; the worker wrote every row with `tenant_id` NULL |
| Writing rate-limit tests | The decorator sat above `@router.post`, so nothing was limited — silently |

## Session 4 (2026-12-21): the deployment is live

**The service is running for the first time since 16 November.**

    GET /api/v1/health/ready
    {"status":"ready","checks":{"database":"ok","storage":"ok",
     "transcription_provider":"groq","summarization_provider":"groq"}}

    API  https://dps-interviewer-6.onrender.com   (srv-dblp8ku417fc73b500b0)
    App  https://dps-interviewer-7.onrender.com   (srv-dbm0ni59fdbs73bfo770)
    DB   dps-interviewer-db (dpg-dckmgi9ksfps73eq1ihg-a), free, Oregon, PG16

### Why it had been down, and it was not what the logs first suggested

The crash loop showed `socket.gaierror` -- DNS failure -- because the old database had
been deleted. After a new database was attached the deploy failed differently:

    File ".../sqlalchemy/dialects/postgresql/psycopg2.py", line 697, in import_dbapi
        import psycopg2
    ModuleNotFoundError: No module named 'psycopg2'

Render presents its connection string as `postgresql://...`, labelled "Internal Database
URL". SQLAlchemy maps that scheme to psycopg2, a SYNCHRONOUS driver that is not in the
dependency set, so `create_async_engine` fails at import. The message names neither the
cause nor the fix, and the failure happens in `alembic upgrade head` -- before uvicorn --
so nothing in the application logs explains it.

`Settings._require_async_driver` now rewrites `postgresql://` and the legacy `postgres://`
onto `postgresql+asyncpg://`. It lives in config rather than at the engine so that Alembic
is covered too, which is where the failure actually occurred. Seven regression tests;
removing the fix fails four of them.

This is worth remembering because it would recur on ANY managed provider: Neon, Supabase
and Heroku all hand out the same scheme.

### Notifications (section 14) -- complete, backend and frontend

13 events, in-app channel, per-user preferences, inbox API, and a UI with an unread badge.

Design decisions that are load-bearing:

  * `notify()` never raises and never commits. Section 14 requires that notification
    failure not block core interview operations; catching everything means a caller
    CANNOT make a notification mandatory by accident. Not committing means a notification
    about an approval cannot outlive a rolled-back approval.
  * Deduplication is `UniqueConstraint(user_id, dedupe_key)`, not a lookup, so a retried
    worker job collapses to one row rather than depending on the service remembering.
  * An absent preference means SEND, so a new event type reaches people without every
    existing user opting in.
  * `ACCOUNT_SECURITY` ignores preferences entirely. An attacker holding a session must
    not be able to mute the warning about it.
  * Notifications carry a title, a short body and a resource REFERENCE -- never transcript,
    summary or assessment text. This is the most widely read table in the system, and an
    email channel would copy its contents off the platform.

`user.invitation` is deliberately NOT wired: its recipient has no account yet, so an
in-app notification would have no reader, and no email channel exists. Wiring it would
have produced a green checkbox and no delivered message.

### Two defects caught before they shipped

**Runtime-resolved enum members.** `NotificationEvent.REVIEW_APPROVED` and
`.REVIEW_CORRECTION_REQUESTED` do not exist; the members are `PRINCIPAL_APPROVED` and
`CORRECTION_REQUESTED`. Because the attribute is resolved when the LINE RUNS, the module
imported cleanly and the error would have appeared only when a principal approved an
interview -- a 500 on the one action the reviewer needed. A source scan now pins every
reference (`test_every_notification_event_reference_in_the_app_resolves`), verified by
reintroducing a bad name.

**`Candidate.full_name` does not exist** (the column is `.name`), which made every
interview creation a 500. Caught by the cross-tenant journey tests, which exercise the
HTTP layer rather than the service layer.

Both are the same shape: an attribute that type checking would have caught, in a code path
no import touches. This is the strongest argument yet for clearing the mypy backlog.

### Correction to an earlier claim in this document

Previous sessions recorded that the mypy backlog "includes two real bugs in admin.py".
**That is wrong, and it has been checked:** SQLAlchemy 2.0.59 folds `or_(cond, False)` to
`cond` correctly, and `storage_key` exists on both `Recording` and `StoredDocument`. The
admin.py errors are typing gaps, not defects. The backlog is still worth clearing -- see
the two defects above -- but not for that reason.

### Scoping guard: a stronger property rather than a waiver

The guard flagged the notifications router, correctly, since notification rows carry
`tenant_id`. Rather than add it to the legacy allowlist, the guard now PROVES that every
handler querying those rows filters on `user_id == user.id`. That is strictly narrower
than tenant scoping, because a user reaches an organization only through `Membership`.
Verified by deleting the predicate from `mark_read` and confirming the guard fails.

### Verification run this session

    Backend          271 tests, 0 failures
    Frontend          43 tests (was 35), typecheck clean, build clean
    ruff             clean
    mypy             new files clean; 52-error backlog untouched
    Migrations       c1d2e3f40005 round-trips on SQLite AND real PostgreSQL 16
    Production       /health/ready green; 62 endpoints; app shell renders

Note: `tsc --noEmit` passed an unused type import that `tsc -b` rejected. The BUILD is the
stricter gate of the two.

Note: the SQLite test database is not reset between runs, and stale rows from an
interrupted run cause confusing "Email already exists" failures in unrelated tests. Delete
`backend/test_dps.db` when a failure looks impossible.

## Next session: start here

### Verified working in production
Database, R2 storage, Groq providers, migrations, 62 endpoints, the app shell and sign-in
page. The admin account seeds as `admin@dps.edu.pk` with `DEFAULT_ADMIN_PASSWORD`.

### Not verified, and why
  * **CORS between the two origins.** It could not be confirmed without signing in, and
    this session had no password and would not ask for one. A single successful login
    settles it.
  * **Load testing** -- needs a running system and a load generator.
  * **Urdu transcription accuracy** -- needs sample audio the school is permitted to share.
    Section 10 asks for a quality claim; making one without authorised audio would be
    fabrication.
  * **Restore from backup** -- no restore has EVER been performed. The runbook is untested.

### Operational, needs a person
  * `healthCheckPath` is still EMPTY on the web service. Set it to
    `/api/v1/health/ready`. Without it Render cannot distinguish a wedged instance from a
    healthy one, which is part of why a five-week outage went unnoticed.
  * The free database **expires 2027-01-20** and is then deleted WITH its snapshots. This
    has now taken the deployment down twice. Move to a provider whose free tier does not
    expire, or diarise it.
  * The free web instance sleeps after 15 minutes idle; the first request then takes
    30-60 seconds. This matters for any demonstration.
  * `R2_ENDPOINT` is set but the code reads `R2_ENDPOINT_URL`. It works only through the
    account-id fallback. Rename it.

### Engineering, in priority order
  1. **Clear the mypy backlog (52 errors).** Two 500-level defects this session were of
     exactly the kind it catches.
  2. **Phase 4 contract migration** -- `NOT NULL` on `tenant_id`, tenant-first indexes,
     drop the legacy `User.role`. Unblocked; needs a maintenance window.
  3. Remaining section 16.1 screens: interview calendar, reports, billing, super-admin
     dashboard (needs a platform-stats endpoint).
  4. Accessibility audit against WCAG 2.2 AA (section 16.5).
  5. Alert rules (section 22).
