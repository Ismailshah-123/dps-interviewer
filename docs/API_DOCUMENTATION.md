# API Documentation

**Base path:** `/api/v1` · **Interactive:** `/docs` (Swagger), `/redoc`, `/openapi.json`

58 paths. The OpenAPI schema is generated from the code and is authoritative; this
document covers the conventions and the decisions a reader cannot infer from the schema.

> **Production note:** `/docs`, `/redoc` and `/metrics` are currently reachable without
> authentication. §24 requires internal documentation and operational endpoints to be
> protected in production. `/metrics` is already behind `METRICS_ENABLED`; the doc routes
> are not. **Outstanding.**

---

## Conventions

### Authentication

```
Authorization: Bearer <access_token>
```

Access tokens last 15 minutes. Refresh tokens rotate on use and are revoked on logout.
Browser clients receive the refresh token as an **HttpOnly, SameSite=strict** cookie
scoped to `/api/v1/auth`, so page scripts never see it; the body field remains for
non-browser clients.

### Tenancy

Every request acts in exactly one organization, resolved from the token's `tenant` claim
and **re-verified against a live active membership on every request**. A user who belongs
to several organizations and specifies none gets `409`, asking the client to choose —
the server does not pick for them.

### Pagination

```json
{ "items": [], "meta": { "total": 0, "skip": 0, "limit": 50, "has_more": false } }
```

`skip` ≥ 0, `limit` 1–100.

### Status codes

| Code | Meaning here |
|---|---|
| `400` | Malformed, or an invalid invitation token |
| `401` | Missing, invalid or expired access token |
| `403` | Authenticated, but lacking the permission — the body names the **permission**, never the role |
| `404` | Absent **or belonging to another tenant**. See below |
| `409` | Valid request, wrong state: duplicate slug, invalid status transition, ambiguous tenant |
| `413` | Upload exceeds `MAX_UPLOAD_BYTES` |
| `415` | MIME type not allowed, or content does not match the declared type |
| `422` | Schema validation failure |
| `429` | Rate limited. Carries `Retry-After` |

### 404 rather than 403 across tenants

A `403` would confirm the record exists in another organization, letting a caller map
another school's IDs from status codes alone without reading a field. **Absent and
belonging-to-another-tenant are deliberately indistinguishable.** This is asserted by
`tests/security/test_cross_tenant_journey.py`.

### Errors

```json
{ "detail": "Human-readable message", "correlation_id": "uuid" }
```

Stack traces and infrastructure details are never returned. Quote the `correlation_id`
when reporting a problem — it ties the response to the server logs.

### Correlation

Send `X-Correlation-ID` to have it echoed and used in logs, or let the server assign one.

---

## Endpoint groups

| Prefix | Purpose |
|---|---|
| `/auth` | Login, refresh, logout, password reset, staff creation, invitation acceptance |
| `/organizations` | Onboarding, settings, branding, branches, invitations |
| `/users` | Staff listing and role changes |
| `/candidates` | Candidate records |
| `/interviews` | Lifecycle, consent, stats, analytics |
| `/recordings` | Upload and download |
| `/processing` | Job status, retry, cancel |
| `/transcriptions` | Transcript read and segment correction |
| `/summaries` | AI summary read |
| `/forms` | Structured interview form, field confirmation, PDF |
| `/reviews` | Review history and decisions |
| `/templates` | Interview templates and versions |
| `/admin` | Jobs, audit, retention, storage library |
| `/health` | `live`, `ready`, `ai` |
| `/meta` | Build and version information |

---

## Rate limits

| Endpoint | Default |
|---|---|
| `/auth/login` | 10/minute per IP |
| `/auth/refresh` | 30/minute per IP |
| `/auth/password-reset/request` | 5/hour per IP |
| `/auth/invitations/accept` | as login — the token is a credential |
| Everything else | 300/minute per IP |

Keyed on the left-most `X-Forwarded-For` entry when `TRUST_FORWARDED_FOR` is set, since
behind Render the socket address is the proxy and would put every caller in one bucket.

---

## Versioning

All routes live under `/api/v1`. There is no second version, and no deprecation policy has
been written. A breaking change should introduce `/api/v2` and run both while clients
migrate; today the frontend and API deploy together, so this has not yet mattered.
