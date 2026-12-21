# DPS Interviewer — Production Readiness Audit

**Audit date:** 2026-12-21
**Repository:** `Ismailshah-123/dps-interviewer`
**Commit audited:** `4432946` ("Complete role-based dashboard and workflow permissions", 2026-11-16) — `main`
**Method:** full repository read, dependency install, test execution, lint execution, migration execution, git state verification. No finding below is reported without running or reading the relevant code.

---

## 0. Executive summary

The codebase is **better engineered than most projects at this stage**. Argon2 password hashing, refresh-token rotation with server-side revocation, HttpOnly cookies, a timezone-correct `UTCDateTime` type, correlation IDs, Prometheus metrics, security headers, a durable job queue with claims and backoff, SHA-256 integrity on uploads, PDF Urdu reshaping, and a production config validator that refuses unsafe settings — these are real, and they were implemented deliberately rather than scaffolded.

It is **not production-ready as a multi-tenant SaaS**, for one structural reason and several concrete defects.

| | |
|---|---|
| **Structural blocker** | There is no tenancy. Zero occurrences of organization / tenant / school_id / branch_id / membership / subscription across 103 Python files and 47 React components. Every school would share one candidate list, one interview list, one storage root, one admin. |
| **Defects found** | 8 failing tests on `main`; CI running 2 of 20 test files; retention purge orphaning recordings in R2; `FORM_EXTRACTION_PROVIDER` as dead config; no rate limiting despite the dependency being installed |
| **Fixed in this pass** | All 8 test failures, the retention bug, a preview-tier model on the official-form path, the dead provider setting, 62 lint findings, and the CI gap. Suite went **66 passed / 8 failed → 86 passed / 2 skipped** |

### Verified git state

The assignment asked for this to be checked rather than assumed.

| Claim | Verified result |
|---|---|
| PR #5 merged | **True.** `feature/dynamic-interview-qa-review` tip `d17015d` is an ancestor of `origin/main`; `git log origin/main..d17015d` is empty |
| Current `main` | `4432946` |
| Working tree | Clean at audit start |
| Feature branches | 11 unmerged remote branches remain (see TD-1) |
| Migration heads | **1** (`b7c8d9e10f12`) — linear, not branched. The doubled Alembic log lines are a duplicated log handler, not a split history |
| Committed secrets | **None.** Scanned all tracked files for Groq/AWS/private-key/OpenAI patterns. `.gitignore` is thorough; `.env.example` files contain placeholders only |

### Severity counts

| Severity | Count | Fixed now | Remaining |
|---|---|---|---|
| Critical | 3 | 1 | 2 |
| High | 10 | 5 | 5 |
| Medium | 11 | 2 | 9 |
| Low | 7 | 2 | 5 |

---

## 1. Existing architecture

**Backend** — FastAPI + SQLAlchemy 2.0 async + Alembic, 103 files / ~6,600 LOC.

```
app/
  api/        14 routers, all under /api/v1
  core/       config (pydantic-settings), security (Argon2 + JWT HS256),
              observability, request_context
  db/         async engine, session factory, declarative base
  models/     17 tables in one models.py
  schemas/    pydantic request/response models
  services/   auth, authorization, workflow, audit, retention, form_extraction
              storage/        local + R2, behind get_storage()
              transcription/  faster-whisper | groq | deterministic, behind a factory
              summarization/  ollama | groq | deterministic, behind a factory
              pdf/            reportlab generator + archive
  workers/    processor.py (980 LOC — the largest file), runner.py
```

**Frontend** — React 19 + Vite + TanStack Query + Radix + Tailwind 4, 47 `.tsx` / 13 `.ts`.

**Data model** — 17 tables: `users`, `password_reset_tokens`, `refresh_sessions`, `candidates`, `interviews`, `consent_records`, `recordings`, `stored_documents`, `processing_jobs`, `transcripts`, `transcript_segments`, `summaries`, `interview_templates`, `interview_template_versions`, `interview_forms`, `interview_form_field_values`, `interview_reviews`, `audit_events`, `login_attempts`.

**Interview lifecycle** — 16 states in `InterviewStatus`, with transitions validated in `services/workflow.py` and an `InvalidTransition` exception mapped to HTTP 409.

---

## 2. Existing implemented functionality

Verified working by reading the implementation and running the tests.

| Area | Evidence |
|---|---|
| Argon2id password hashing | `core/security.py` uses `argon2.PasswordHasher` |
| Refresh rotation + revocation | `services/auth.py:rotate_refresh_token` uses `SELECT … FOR UPDATE`, marks `revoked_at`, issues a new pair |
| HttpOnly refresh cookie | `api/auth.py:_set_refresh_cookie` — `httponly`, `samesite=strict`, path-scoped to `/api/v1/auth`, `secure` in production |
| Account lockout | 5 failed attempts → 15-minute lock (`services/auth.py`) |
| Login attempt log | `login_attempts` table with hashed IP |
| Production config guard | `Settings.validate_production_safety` refuses auto-schema, demo reset tokens, the default admin password, SQLite, and wildcard CORS in production |
| Durable job queue | `processing_jobs` with `attempts`, `max_attempts`, `next_attempt_at`, `locked_at`, `heartbeat_at`, unique `idempotency_key` |
| Graceful worker shutdown | `workers/runner.py` handles SIGINT/SIGTERM |
| Upload integrity | SHA-256 stored per recording and per document; magic-byte validation in `validate_audio_header` |
| Path traversal defence | `LocalPrivateStorage.path_for` raises on `../` |
| Private R2 access | `presign_get` clamps expiry to 60–900 s; no public URLs anywhere |
| Transcript correction trail | `TranscriptSegment` keeps `original_text`, `is_human_edited` |
| AI provenance | `Summary` stores `provider`, `model_name`, `prompt_version` |
| No fabricated AI output | `UnavailableTranscriptionProvider` / `UnavailableSummarizationProvider` raise rather than return canned text; `deterministic-test` providers are rejected unless `ENVIRONMENT=test` |
| Urdu PDF rendering | `arabic-reshaper` + `python-bidi`; **verified** all 400 repetitions of a long answer survive into the PDF |
| Security headers | `nosniff`, `DENY`, `no-referrer`, `Permissions-Policy`, HSTS in production |
| Correlation IDs | Request middleware sets and echoes `X-Correlation-ID` |
| Health endpoints | `/health/live`, `/health/ready` (DB + storage), `/health/ai` (non-billable) |
| Optimistic concurrency | `postgres/test_concurrency_acceptance.py` covers concurrent review |

---

## 3. Partially implemented functionality

### PART-1 — RBAC exists but is role-name based, not permission based — **High**
- **File:** `services/authorization.py` (48 LOC), `api/deps.py:require_roles`
- **Problem:** Authorization is a set of `user.role == Role.X` comparisons spread across modules. There are 4 roles (`administrator`, `interviewer`, `reviewer`, `principal`) against the 6 the specification requires, and no permission registry. `REVIEWER` is marked legacy in the enum but still carries review rights.
- **Impact:** Adding Super Admin, School Administrator or HR Manager means editing every call site. The spec's "avoid scattered role-name checks" is not met.
- **Fix:** Central `Permission` enum + `ROLE_PERMISSIONS` mapping + a `require_permission(...)` dependency. Keep `require_roles` as a thin wrapper during migration.
- **Verification:** A test asserting every router dependency resolves to a permission, and a matrix test of allowed/denied per role.

### PART-2 — Audit logging is implemented but incomplete — **Medium**
- **File:** `services/audit.py`, `models.AuditEvent`
- **Problem:** The table and helper are good (actor, action, resource, correlation ID, metadata). But `record_audit` is called on a subset of events, and there is no DB-level protection against modification — any code holding a session can update or delete rows.
- **Impact:** The spec requires tamper-resistant audit. Approval decisions are institutional records.
- **Fix:** Call `record_audit` on every state transition; add a PostgreSQL rule or trigger rejecting `UPDATE`/`DELETE` on `audit_events`; grant the application role `INSERT`/`SELECT` only.
- **Verification:** A test asserting an `UPDATE` on `audit_events` raises; coverage test that each `InterviewStatus` transition emits an event.

### PART-3 — Retention covers recordings only — **High** (`RET-3`)
- **File:** `services/retention.py`
- **Problem:** Only `Recording` rows are purged. `Transcript`, `TranscriptSegment`, `Summary` and `StoredDocument` are kept indefinitely. Transcripts hold the full confidential content of the interview.
- **Impact:** Deleting the audio while keeping a verbatim transcript forever does not satisfy a retention policy; it just changes the medium.
- **Fix:** Extend the purge to transcripts, summaries and PDFs with separate windows (spec: recordings ~1 week, reports ~2–3 months).
- **Verification:** Extend `tests/unit/test_retention.py` with per-entity window cases.

### PART-4 — Observability has metrics and logs but no alerts — **Medium**
- **File:** `core/observability.py`, `/metrics`
- **Problem:** Prometheus counters and histograms exist and are wired. No alert rules, no scrape config, no dashboards in the repository.
- **Fix:** Commit `ops/alerts.yml` for the eight alert conditions in spec §22.
- **Verification:** `promtool check rules`.

---

## 4. Broken functionality

### BROKEN-1 — 8 tests failing on `main` — **High** — ✅ **FIXED**
- **Files:** `tests/integration/test_auth.py`, `tests/security/test_session_cookies.py`, `tests/unit/test_config_safety.py`, `tests/unit/test_groq_adapters.py`, `tests/unit/test_v14_demo_ai.py`, `tests/unit/test_pdf_generator.py`
- **Problem:** Three root causes.
  1. Commit `2730ae3` changed `default_admin_email` to `admin@dps.edu.pk`. `conftest.py` pinned `DEFAULT_ADMIN_PASSWORD` but not `DEFAULT_ADMIN_EMAIL`, so every test logging in as `admin@dps.example.com` got 401. (3 failures)
  2. `form_extraction_provider` defaults to `"groq"`, so the production validator demands `GROQ_API_KEY` — the "valid production configuration" test never supplied one. (1 failure)
  3. Assertions hard-coding model names and a line-wrap-sensitive phrase count. (4 failures)
- **Impact:** A broken suite trains the team to ignore red. The admin-email break in particular meant authentication regressions would have gone unnoticed.
- **Fix applied:** Pinned both halves of the admin identity and exported `ADMIN_CREDENTIALS` as a single source of truth; supplied the key and added two tests pinning the real invariant; changed assertions to test contracts rather than literals.
- **Verification:** `pytest tests/` → **86 passed, 2 skipped** (was 66 passed, 8 failed, 1 skipped).

### BROKEN-2 — Retention purge orphans recordings in R2 — **Critical** — ✅ **FIXED**
- **File:** `services/retention.py`
- **Problem:** `purge_old_recordings` constructed `LocalPrivateStorage()` directly, ignoring `STORAGE_PROVIDER` and the existing `get_storage()` factory. Under `STORAGE_PROVIDER=r2` — the production configuration — it deleted the `Recording` **rows** but asked local disk to delete the **objects**.
- **Impact:** Every purged recording stayed in the R2 bucket with the only record of its existence removed. Confidential interview audio outliving its retention window, unreferenced and unrecoverable, while the admin endpoint reported it deleted. This is a privacy failure, not just a bug.
- **Fix applied:** Route through `get_storage()`; verify the object is absent before dropping the row; emit a `recording.retention_deleted` audit event per deletion; return a per-recording report with failure stages.
- **Verification:** `tests/unit/test_retention.py`, 7 tests. **Confirmed the tests catch the original defect** — reintroducing `LocalPrivateStorage()` fails 3 of them, including `test_purge_uses_the_configured_storage_provider`.

### BROKEN-3 — `FORM_EXTRACTION_PROVIDER` was dead config — **Medium** — ✅ **FIXED**
- **File:** `core/config.py:44`, `workers/processor.py:754`
- **Problem:** The setting was declared and read only by the production boot validator. The worker called `DPSFormExtractor()` directly, so setting it to anything else changed nothing.
- **Impact:** An operator disabling form extraction would find it still running and still demanding a Groq key.
- **Fix applied:** Added `get_form_extraction_provider()` mirroring the two existing factories; routed the worker through it. The unavailable provider raises rather than returning content. Default unchanged (`"groq"`), so deployments behave as before.
- **Verification:** `tests/integration/test_workflow_api.py` patches the factory; full suite green.

---

## 5. Missing functionality

### MISS-1 — No multi-tenancy at all — **Critical** — ⚠️ **OPEN, largest item**
- **Files:** entire `models/`, `api/`, `services/`, `frontend/src/`
- **Evidence:** `grep -rniE "organi[sz]ation|tenant|school_id|branch_id|membership|subscription"` across `backend/app` and `frontend/src` returns **0 matches**.
- **Problem:** No `Organization`, `School`, `Branch`, `Membership`, `Invitation` or `Subscription` entity. `User.role` is a single global string. `Candidate`, `Interview`, `Recording` and every other table has no tenant column. `GET /api/v1/candidates` returns every candidate in the database. Storage keys carry no tenant prefix.
- **Impact:** Two schools on this platform share one candidate list, one interview list, one storage root and one administrator. Every acceptance criterion in spec §3, §17 and §18 fails. This is the single thing standing between the current system and the stated product.
- **Fix:** Expand-and-contract migration — detailed design in `docs/MULTI_TENANT_ARCHITECTURE.md` (next deliverable). Summary: add nullable `tenant_id` to all 17 tables → backfill every existing row to a single "DPS" organization → make the column non-nullable → add a tenant-scoped session dependency → make every repository method tenant-aware → add tenant prefixes to storage keys → add `tenant_id` to `ProcessingJob` → add cross-tenant security tests → consider PostgreSQL RLS as a second layer once connection-pool context handling is proven.
- **Verification:** Journey E from spec §25 — School A user requests a School B resource by ID and receives 404 — asserted across candidates, interviews, recordings, transcripts, PDFs, reviews, users, exports and background jobs.
- **Estimate:** This is the bulk of the remaining work. It must not be rushed: a partial tenancy implementation is more dangerous than none, because it looks safe.

### MISS-2 — No rate limiting — **High** — ⚠️ **OPEN**
- **File:** `pyproject.toml` declares `slowapi>=0.1.9`; `grep -rn "slowapi\|Limiter\|rate_limit" app/` returns **0 matches**
- **Problem:** The dependency is installed and shipped but never wired. The only brute-force defence is per-account lockout (5 attempts / 15 min), which is per-email: an attacker spraying one password across many accounts is unthrottled, and an attacker can lock out any user whose email they know.
- **Impact:** Credential stuffing and targeted denial-of-service against named staff. Spec §5 and §19 both require rate limiting.
- **Fix:** Wire `slowapi` with IP-based limits on `/auth/login`, `/auth/refresh`, `/auth/password-reset/request`, and a global default. Keep account lockout as the second layer.
- **Verification:** A test asserting the 6th login from one IP within the window returns 429.

### MISS-3 — `request_max_body_bytes` is never enforced — **Medium** — ⚠️ **OPEN**
- **File:** `core/config.py:74`; no reference anywhere in `app/`
- **Problem:** Declared and unused. Upload size is bounded inside `save_upload` (`max_upload_bytes`), so recordings are protected, but no other endpoint bounds its body.
- **Fix:** Middleware rejecting oversized `Content-Length` with 413 before the body is read.
- **Verification:** Test posting an oversized JSON body to a non-upload endpoint.

### MISS-4 — No scheduled retention worker — **High** (`RET-2`) — ⚠️ **OPEN**
- **File:** `api/admin.py:50` is the only caller of `purge_old_recordings`
- **Problem:** Retention runs only when an administrator manually POSTs. There is no scheduler.
- **Impact:** In practice, retention is not enforced. Spec §9 requires a scheduled cleanup worker.
- **Fix:** Add a periodic task to `workers/runner.py` with a configurable interval and a leader guard so multiple workers do not purge concurrently.
- **Verification:** Integration test with a wound-forward clock.

### MISS-5 — Notification system absent — **Medium** — ⚠️ **OPEN**
- **Problem:** None of the 13 events in spec §14 are implemented. No in-app notifications, no `notifications` table, no preferences, no delivery status.
- **Fix:** `notifications` table + in-app feed first; email behind a configurable provider later. Never place transcript content in a notification body.

### MISS-6 — Frontend areas missing — **Medium** — ⚠️ **OPEN**
- **Evidence:** `frontend/src/features/` contains `admin`, `auth`, `candidates`, `dashboard`, `interviews`, `recording`.
- **Missing vs spec §16.1:** Interview Calendar, Review Center (review is embedded in the interview workspace), Reports, Branch Management, Notifications, Audit History, Subscription/Billing.

### MISS-7 — No subscription or billing model — **Low** (deliberately deferred) — ⚠️ **OPEN**
- Spec §18 explicitly says not to add payment complexity before the core platform is reliable. Agreed. Noted for completeness, not recommended yet.

### MISS-8 — No Infrastructure-as-Code for Render — **Medium** — ⚠️ **OPEN**
- **Problem:** No `render.yaml`. Service configuration lives only in the Render dashboard, so it is unreviewable and unreproducible. `docker-compose.yml` exists but is a local-development artifact.
- **Note:** `workers/runner.py` exists and handles signals correctly, but **whether a worker service is actually running on Render cannot be verified from the repository**. This needs checking in the dashboard — see Blockers.

---

## 6. Security findings

| ID | Severity | Finding | File | Status |
|---|---|---|---|---|
| SEC-1 | Critical | No tenant isolation — any authenticated user can read any record by ID | all routers | Open (MISS-1) |
| SEC-2 | High | No rate limiting; account lockout is per-email so it is also a DoS vector against known staff | — | Open (MISS-2) |
| SEC-3 | High | Audit rows are modifiable by any code holding a session | `models.AuditEvent` | Open (PART-2) |
| SEC-4 | Medium | JWT uses HS256 with a single shared secret; no `kid`, no rotation path | `core/security.py` | Open |
| SEC-5 | Medium | Access tokens are not revocable before expiry (15 min). Deactivating an account leaves a valid token working | `api/deps.py` | Open — mitigated by `is_active` being re-checked on every request |
| SEC-6 | Medium | No request body size cap outside uploads | — | Open (MISS-3) |
| SEC-7 | Low | `expose_demo_reset_token` returns a live reset token in the response body | `api/auth.py` | Mitigated — production validator refuses it |
| SEC-8 | Low | 4 bare `raise HTTPException` inside `except` swallowed the original cause | `admin/auth/deps/recordings` | ✅ Fixed (exception chaining) |
| SEC-9 | Low | `from .models import *` hid undefined names from static analysis | `models/__init__.py` | ✅ Fixed |

**Positives worth recording:** no committed secrets; no SQL string interpolation anywhere (all queries use the SQLAlchemy expression language); no public storage URLs; magic-byte validation on uploads; path-traversal rejection; CORS wildcard refused in production; security headers on every response.

---

## 7. Database weaknesses

| ID | Severity | Finding | Fix |
|---|---|---|---|
| DB-1 | Critical | No tenant column on any of the 17 tables | MISS-1 |
| DB-2 | Medium | `AUTO_CREATE_SCHEMA` defaults to `true`. Production is protected by the validator, but staging can silently diverge from the migration history | Default to `false` |
| DB-3 | Medium | No soft deletion. `purge_old_recordings` hard-deletes; `ondelete="CASCADE"` on `interviews` cascades to recordings, transcripts, summaries and forms | Add `deleted_at` where recovery matters |
| DB-4 | Low | `Recording.size_bytes` is `Integer` (2 GB ceiling) while `max_upload_bytes` allows 500 MB — fine today, fragile if the limit rises | `BigInteger` |
| DB-5 | Low | 5 migrations with no downgrade testing | Add a CI `downgrade -1` → `upgrade head` round trip |

**Positives:** foreign keys everywhere with deliberate `ondelete` choices (`RESTRICT` on candidate/interviewer, `CASCADE` on dependent records, `SET NULL` on audit actor); composite indexes on real query paths (`ix_interviews_reviewer_queue`, `ix_processing_job_work`, `ix_processing_job_due`); unique constraints preventing duplicate form fields, transcript segments and document versions; UUID primary keys throughout; pool size, overflow, timeout and recycle all configured.

---

## 8. Performance bottlenecks

| ID | Severity | Finding | Fix |
|---|---|---|---|
| PERF-1 | Medium | Frontend ships a single 802 kB bundle (242 kB gzipped), above Vite's own 500 kB warning. On a school's connection this is a slow first load | Route-level code splitting via `React.lazy` |
| PERF-2 | Medium | `workers/processor.py` is 980 LOC in one module with inline job logic; `processing_worker_batch_size` defaults to 2 | Split per job type; make concurrency configurable per type |
| PERF-3 | Low | No load-test evidence of any kind | Spec §23 requires it before claiming concurrency |

**Positives:** pagination implemented with a consistent `PaginationMeta` contract and a `max_page_limit` cap; async I/O used correctly throughout; the job queue claims work with `locked_at`/`heartbeat_at` rather than polling naively.

---

## 9. Deployment weaknesses

| ID | Severity | Finding | Status |
|---|---|---|---|
| DEP-1 | High | CI ran 2 of ~20 test files, which is how 8 broken tests reached `main` | ✅ Fixed |
| DEP-2 | High | No secret scanning, no dependency vulnerability scanning | ✅ Fixed (gitleaks, pip-audit, npm audit) |
| DEP-3 | Medium | `ruff` and `mypy` declared as dev dependencies but never run | ✅ Fixed (ruff blocking, mypy non-blocking) |
| DEP-4 | Medium | No `render.yaml`; service config is dashboard-only | Open (MISS-8) |
| DEP-5 | Medium | Playwright suite exists (`frontend/e2e/workflow.spec.ts`, 161 lines) but never runs in CI | Open |
| DEP-6 | Medium | Worker service presence on Render unverifiable from the repo | Open — needs dashboard access |

---

## 10. UX problems

| ID | Severity | Finding |
|---|---|---|
| UX-1 | Medium | No role-specific dashboards. Spec §16.2 defines four distinct dashboards; there is one `DashboardPage.tsx` |
| UX-2 | Medium | Accessibility unverified. Radix primitives give a good baseline, but there is no axe run, no keyboard-navigation test, no contrast audit against WCAG 2.2 AA |
| UX-3 | Low | 2 `set-state-in-effect` lint warnings (`useRecorder.ts:39`, `StoragePage.tsx:70`) risk cascading renders in the recording flow — the most failure-sensitive screen |
| UX-4 | Low | No mobile/tablet testing evidence, though recording on mobile is a stated requirement |

---

## 11. Test coverage gaps

| ID | Severity | Finding | Status |
|---|---|---|---|
| QA-1 | High | CI executed 2 of 20 test files | ✅ Fixed |
| QA-2 | High | No cross-tenant security tests — because there is no tenancy | Open (MISS-1) |
| QA-3 | Medium | `mypy app` reports **52 errors in 15 files**, including real ones: `app/api/admin.py:400` accesses `.storage_key` on `Base`, and `:433` passes `StoredDocument` where `Recording` is expected | Open — CI reports non-blocking; burn down, then flip `continue-on-error: false` |
| QA-4 | Medium | Playwright suite not in CI | Open (DEP-5) |
| QA-5 | Medium | PostgreSQL concurrency tests skip unless `DPS_TEST_DATABASE_URL` is set — so they never run in CI | Open — add a Postgres service container |
| QA-6 | Low | No coverage measurement | Open |

---

## 12. Technical debt

| ID | Severity | Finding |
|---|---|---|
| TD-1 | Medium | **11 unmerged remote feature branches.** Each is a potential conflict with the tenancy work and should be merged or deleted before that migration starts |
| TD-2 | Medium | `Role.REVIEWER` marked legacy but still grants review rights, overlapping `PRINCIPAL` |
| TD-3 | Medium | 29 files in `docs/`, many versioned release notes (`v11`–`v18`). None of the 14 documents spec §28 requires existed before this audit |
| TD-4 | Low | 830 lint findings had accumulated unreviewed | ✅ 62 real ones fixed; style exemptions now recorded explicitly in `pyproject.toml` |
| TD-5 | Low | Duplicated logging handler produces doubled Alembic output |

### AI-1 — Model configuration disagreed across three files — **Medium** — ✅ **RESOLVED**

The three places that set Groq models specified three different pairs:

| Source | Transcription | Summary | Form extraction |
|---|---|---|---|
| `backend/app/core/config.py` | `whisper-large-v3` | `openai/gpt-oss-120b` | `qwen/qwen3.8-27b` |
| `.env.demo.example` | `whisper-large-v3-turbo` | `openai/gpt-oss-20b` | — |
| `docker-compose.yml` | `whisper-large-v3` | `openai/gpt-oss-120b` | `qwen/qwen3.8-27b` |

The owner confirmed the higher-quality pair is intended. All three sources now specify
`whisper-large-v3` + `openai/gpt-oss-120b`, and `test_model_configuration_agrees_across_all_sources`
fails if they drift apart again.

### AI-2 — Form extraction ran on a **preview-tier** model — **High** — ✅ **FIXED**

- **File:** `core/config.py` (`groq_form_model`), `docker-compose.yml`
- **Problem:** `groq_form_model` was `qwen/qwen3.8-27b`. Verified against
  `https://console.groq.com/docs/models` on 2026-12-21: that ID exists but is **preview tier**,
  not production. Groq's own documentation states preview models are intended for evaluation
  only and should not be used in production, as they may be discontinued at short notice.
- **Impact:** This is the path that fills the **official DPS interview form** — arguably the
  most consequential AI call in the product. Groq's Qwen line has been deprecated repeatedly
  (`qwen3-32b` → `qwen3.6-27b` → shutdown 2026-09-14), with `openai/gpt-oss-120b` named by
  Groq as the migration target. A short-notice discontinuation would have broken form
  extraction in production with no warning.
- **Fix applied:** `groq_form_model` is now `openai/gpt-oss-120b` — production tier, and
  larger than the model it replaces (120B vs 27B), so this improves quality rather than
  trading it away. Confirmed `gpt-oss-120b` supports the `response_format: json_schema` with
  `strict: true` that the extractor relies on, and accepts `reasoning_effort`, so nothing in
  the request shape breaks.
- **Verification:** `test_groq_models_are_production_tier_not_preview` asserts every
  configured Groq model is on the production tier, so a preview model cannot creep back in.

### AI-3 — Form extraction reasoning effort was hardcoded — **Low** — ✅ **FIXED**

- **File:** `services/form_extraction.py:111`
- **Problem:** `reasoning_effort` was hardcoded to `"low"` on the official-form path, with no
  way to tune it.
- **Fix applied:** Now reads `GROQ_FORM_REASONING_EFFORT`, defaulting to `"medium"` for better
  extraction accuracy, validated at startup against `low|medium|high` so a bad value fails the
  boot rather than surfacing as a Groq 400 part-way through an interview.
- **Note:** `medium` is a deliberate middle. Set it to `high` for maximum accuracy at more cost
  and latency, or back to `low` to restore the previous behaviour.

## 13. Production risks

1. **Cross-tenant data exposure** (MISS-1) — the moment a second school is onboarded. Release-blocking.
2. **Confidential recordings surviving retention** (BROKEN-2) — ✅ fixed, but any purge already run against R2 has left orphaned objects. **Audit the bucket for objects with no matching `recordings` row.**
3. **Retention not actually running** (MISS-4) — recordings accumulate indefinitely.
4. **Credential stuffing** (MISS-2).
5. **Unverified worker deployment** (DEP-6) — if no worker runs on Render, every recording queues and nothing processes. Jobs are durable, so nothing is lost, but the product does nothing.
6. **Untested backups** — `docs/backup-and-recovery.md` exists; no restoration has been demonstrated. A backup is not a backup until restored.

---

## 14. Prioritised remediation plan

### Done in this pass
| # | Item | Evidence |
|---|---|---|
| 1 | 8 failing tests fixed | 86 passed / 2 skipped |
| 2 | Retention R2 orphaning fixed | 7 regression tests, verified to catch the original defect |
| 3 | `FORM_EXTRACTION_PROVIDER` made functional | Factory + routed worker |
| 4 | CI runs the full suite, lint, types, migrations, single-head check, secret and dependency scanning | All steps verified locally |
| 5 | 62 real lint findings fixed; exemptions documented | `ruff check app tests` clean |

### P0 — before any second school touches the platform
| # | Item | Finding |
|---|---|---|
| 6 | Implement multi-tenancy (expand-and-contract) | MISS-1 / SEC-1 / DB-1 |
| 7 | Cross-tenant security test suite (spec Journey E) | QA-2 |
| 8 | Audit the R2 bucket for orphans left by the old purge | BROKEN-2 fallout |
| 9 | Verify the Render worker service is running | DEP-6 |

### P1 — before production use by one school
| # | Item | Finding |
|---|---|---|
| 10 | Wire `slowapi` rate limiting | MISS-2 |
| 11 | Scheduled retention worker | MISS-4 |
| 12 | Extend retention to transcripts, summaries and PDFs | PART-3 |
| 13 | Make `audit_events` append-only at the database level | PART-2 / SEC-3 |
| 14 | Central permission registry replacing role-name checks | PART-1 |
| 15 | Demonstrate a restore from backup | §13.6 |

### P2 — production quality
| # | Item | Finding |
|---|---|---|
| 16 | Clear the 52 mypy errors, then make the gate blocking | QA-3 |
| 17 | Playwright + PostgreSQL tests in CI | QA-4 / QA-5 |
| 18 | Role-specific dashboards | UX-1 |
| 19 | Notification system | MISS-5 |
| 20 | `render.yaml` | MISS-8 |
| 21 | Bundle code splitting | PERF-1 |
| 22 | Accessibility audit against WCAG 2.2 AA | UX-2 |
| 23 | Merge or delete the 11 stale branches | TD-1 |
| 24 | Load testing | PERF-3 |

### P3 — commercial SaaS
Subscriptions, billing, usage metering, plan enforcement (spec §18) — correctly deferred until the core is reliable.

---

## Blockers requiring your input or access

| # | Blocker | What I need |
|---|---|---|
| B-1 | Cannot push to GitHub | Connect GitHub in claude.ai → Settings → Connectors |
| B-2 | Render dashboard | Cannot verify the deployed commit, whether a worker service exists, or environment configuration |
| B-4 | Retention policy confirmation | Spec states ~1 week for recordings and ~2–3 months for reports; the code default is 365 days. Needs the school administrator's sign-off before enforcement |
| B-5 | Urdu transcription quality | Spec §10 forbids claiming reliable Urdu or mixed-language transcription without evaluating representative audio. That needs authorised real recordings; I will not assert a word error rate without them |
| B-6 | R2 bucket access | To audit for orphaned objects left by the old purge |

---

## Verification commands

Every result in this document is reproducible:

```bash
# Backend
cd backend && python -m venv .venv && .venv/bin/pip install -e ".[dev]"
export DPS_ENV_FILE="" SECRET_KEY="test-only-secret-key-with-more-than-thirty-two-characters" ENVIRONMENT="test"
.venv/bin/python -m pytest tests/ -q     # 86 passed, 2 skipped
.venv/bin/ruff check app tests           # All checks passed!
.venv/bin/mypy app                       # 52 errors in 15 files (tracked, QA-3)
DATABASE_URL="sqlite+aiosqlite:///./m.db" .venv/bin/alembic upgrade head
DATABASE_URL="sqlite+aiosqlite:///./m.db" .venv/bin/alembic heads   # 1 head

# Frontend
cd frontend && npm ci
npm run lint && npm run typecheck && npm test && npm run build   # all pass; 24 tests

# Tenancy evidence
grep -rniE "organi[sz]ation|tenant|school_id|branch_id|membership|subscription" \
  --include='*.py' --include='*.tsx' --include='*.ts' backend/app frontend/src | wc -l   # 0

# PR #5 merge state
git merge-base --is-ancestor d17015de397003057c0dbab4a735dfb711bcf499 origin/main && echo MERGED
```
