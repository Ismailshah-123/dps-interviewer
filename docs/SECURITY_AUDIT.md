# Security Audit

**Date:** 2026-12-21 · **Scope:** backend, frontend, CI, deployment configuration
**Method:** code read, dependency install, test and lint execution, live Render inspection

This supersedes the security section of `PRODUCTION_READINESS_AUDIT.md` with the work
completed since. Findings fixed in this pass are marked ✅; open ones carry their severity.

---

## Resolved

| ID | Severity | Finding | How it was fixed |
|---|---|---|---|
| SEC-1 | Critical | **No tenant isolation.** Any authenticated user could read any record by ID | `TenantSession` scopes every tenant-owned read and write; all 11 routers converted; 18 cross-tenant journey tests through the real API. **Verified by injecting a leak:** 6 of the 18 fail when the filter is removed |
| SEC-2 | High | **No rate limiting.** `slowapi` shipped as a dependency with zero references. Only per-account lockout existed, so credential stuffing was unthrottled and a known email could be locked out at will | IP limits on login, refresh and password reset. Two *silent* failure modes found: the decorator sat above `@router.post` (so the router registered the undecorated function), and the limit string was frozen at import |
| SEC-3 | High | **Audit rows were modifiable** by any code holding a session | Database triggers reject `UPDATE`/`DELETE` on `audit_events`, plus a `before_flush` guard. Tested against raw SQL that bypasses the ORM |
| SEC-8 | Low | 4 bare `raise HTTPException` inside `except` swallowed the original cause | Exception chaining with `from exc` |
| SEC-9 | Low | `from .models import *` hid undefined names from static analysis | Explicit `__all__` |
| — | Critical | **Retention purge orphaned recordings in R2.** It deleted the rows but asked local disk to delete the objects, and reported success | Routes through `get_storage()`, verifies absence before dropping the row, audits each deletion |
| — | High | **Form extraction ran on a preview-tier model** (`qwen/qwen3.8-27b`) on the path that fills the official DPS form | Moved to `openai/gpt-oss-120b`, production tier and larger. A test now refuses any non-production-tier Groq model |
| — | Medium | **Privilege escalation via invitations** would have existed the moment invitations shipped | An organization cannot grant `super_admin` |

---

## Open

| ID | Severity | Finding | Recommendation |
|---|---|---|---|
| SEC-4 | Medium | JWT uses HS256 with a single shared secret. No `kid`, no rotation path | Add a key id and accept two keys during rotation. Until then, rotating `SECRET_KEY` logs everyone out |
| SEC-5 | Medium | Access tokens are not revocable before expiry (15 min) | Mitigated: `is_active` and membership are re-checked on **every** request, so deactivation takes effect immediately in practice. A deny-list would close the remaining window |
| SEC-6 | Medium | `REQUEST_MAX_BODY_BYTES` is declared and never enforced outside uploads | Middleware rejecting oversized `Content-Length` before the body is read |
| SEC-7 | Low | `EXPOSE_DEMO_RESET_TOKEN` returns a live reset token in the response body | Mitigated: the production validator refuses to boot with it enabled |
| SEC-10 | Medium | No automated dependency CVE gate | `pip-audit` and `npm audit` run in CI but are `continue-on-error` until the current advisory list is triaged |

---

## What was verified as sound

Worth recording, because the audit found genuinely good work here:

- **Argon2id** password hashing (`argon2.PasswordHasher`), not bcrypt or worse
- **Refresh token rotation** with `SELECT … FOR UPDATE`, server-side revocation and reuse detection
- **HttpOnly, SameSite=strict** refresh cookie, path-scoped to `/api/v1/auth`, `secure` in production
- **No SQL string interpolation anywhere** — every query uses the SQLAlchemy expression language
- **No committed secrets.** All tracked files scanned for Groq, AWS, OpenAI and private-key patterns
- **No public object URLs.** R2 access is via signed URLs with expiry clamped to 60–900 s
- **Magic-byte validation** on uploads — the declared MIME type is not trusted
- **Path traversal rejected** in `LocalPrivateStorage.path_for`
- **Security headers** on every response: `nosniff`, `DENY`, `no-referrer`, `Permissions-Policy`, HSTS in production
- **The production config validator** refuses to start on auto-schema, demo tokens, the default admin password, SQLite, or wildcard CORS

---

## Design decisions worth stating

**404, never 403, for another tenant's record.** A 403 confirms the record exists
elsewhere, letting an attacker map another school's IDs from status codes alone without
reading a field. Absent and forbidden are indistinguishable, and a test asserts it.

**Identical failure messages.** Invalid invitation tokens return one message whether the
token is absent, expired, revoked or used — otherwise a holder of one token can probe for
others. The 429 body likewise does not vary by whether the email exists, so the rate
limiter cannot become an account-enumeration oracle.

**Permission names in 403 bodies, never role names.** The response says
`staff:invite` is required, not which role holds it, so it does not disclose how an
organization arranges its roles.

**The invited email is authoritative.** Accepting an invitation uses the email the
invitation was issued to, not one supplied in the request body — otherwise a token could
be redeemed for an account its sender never approved.

---

## Not assessed

Stated plainly, because §19 forbids claiming compliance without assessment:

- **No regulatory compliance assessment.** No GDPR, no local data-protection review. The
  platform has privacy *controls*; that is not the same as compliance.
- **No penetration test.** Everything here is code review and automated testing.
- **No threat model document.**
- **Frontend security beyond lint and type checks.** No XSS review of the React code.
