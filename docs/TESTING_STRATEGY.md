# Testing Strategy

**Current state:** 232 passed, 2 skipped. Baseline when this work started: 66 passed,
**8 failed**, with CI running 2 of 20 test files.

---

## Running

```bash
cd backend && python -m venv .venv && .venv/bin/pip install -e ".[dev]"
export DPS_ENV_FILE="" SECRET_KEY="test-only-secret-key-with-more-than-thirty-two-characters" ENVIRONMENT="test"
.venv/bin/python -m pytest tests/ -q
.venv/bin/ruff check app tests migrations
```

Frontend: `cd frontend && npm ci && npm run lint && npm run typecheck && npm test && npm run build`

---

## Layout

| Directory | Covers |
|---|---|
| `tests/unit/` | Pure logic: config validation, state transitions, PDF generation, retention, permissions, generated-doc currency |
| `tests/integration/` | Database and HTTP together: auth, the full workflow, migrations, onboarding |
| `tests/security/` | Isolation, authorization, rate limiting, audit immutability, session cookies |
| `tests/postgres/` | Concurrency behaviour that SQLite cannot express. **Skipped unless `DPS_TEST_DATABASE_URL` is set — so they do not run in CI yet** |
| `frontend/e2e/` | Playwright. **Not yet in CI** |

---

## Principles this suite follows

**A test that cannot fail is not a test.** Where a guarantee matters, the test was
verified by *breaking the code and watching it fail*:

| Guarantee | Verification |
|---|---|
| Tenant isolation | Removed the filter from `TenantSession.select()` and the check from `get()` → 6 of 18 journey tests failed; restored → all passed |
| Retention uses the configured provider | Reintroduced `LocalPrivateStorage()` → 3 of 7 failed |
| The scoping guard catches new violations | Added an unscoped `select(Candidate)` to `users.py` → failed with file and line |

**Test the contract, not the literal.** `test_groq_adapters` asserted hard-coded model
names and broke when a default changed, with no adapter bug. It now pins the setting and
asserts the adapter forwards *the configured model*.

**Pin the test's own fixtures.** `conftest` pins both halves of the seeded admin identity.
Previously only the password was pinned, so changing the production default email silently
broke every test that logged in — and CI did not run those files.

**Pin migration tests to their revision.** The migration tests seed with Core inserts
naming explicit columns, not the ORM. Seeding through today's models couples a test of an
older revision to the current schema; adding `legal_hold` broke six such tests before this
was fixed.

**Assert both directions.** A permission matrix that only checks grants passes happily
while a role quietly holds everything. There are tests that no role holds every
permission, and that an unknown role gets nothing rather than everything.

**Isolate a feature that would otherwise break unrelated tests.** Rate limiting is off for
the suite and enabled only by its own module. Every test shares one client address, so a
realistic login limit would fail the journey tests for an unrelated reason. (This was
learned the hard way — one commit shipped with the suite red for exactly this.)

---

## CI pipeline

`.github/workflows/quality.yml`, three jobs:

**backend** — ruff (blocking) · mypy (non-blocking, 52 pre-existing errors tracked) ·
`alembic upgrade head` · single-migration-head check · **the full pytest suite**

**frontend** — oxlint · `tsc` · vitest · production build

**security** — gitleaks over full history · `pip-audit` · `npm audit` (last two
non-blocking until triaged)

The full-suite step is the important one. CI previously ran two hand-picked files, which
is exactly how 8 broken tests reached `main`: the files that broke were not among the two
that ran.

---

## Gaps

| Gap | Severity | Note |
|---|---|---|
| Playwright not in CI | Medium | The suite exists (`frontend/e2e/workflow.spec.ts`) and is not executed |
| PostgreSQL tests skipped in CI | Medium | Needs a Postgres service container. Concurrency and advisory-lock behaviour are therefore untested in CI |
| 52 mypy errors | Medium | Includes two real bugs in `admin.py` where the wrong model type is used. Gate is non-blocking until cleared |
| No coverage measurement | Low | |
| No load testing | Medium | §23 requires it before claiming concurrency. None has been done |
| Frontend tests are shallow | Medium | 24 tests; no component tests for the recording flow, which is the most failure-sensitive screen |
