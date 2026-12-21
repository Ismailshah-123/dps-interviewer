# Database Design

**Engine:** PostgreSQL 16+ in production; SQLite via `aiosqlite` for the test suite.
**ORM:** SQLAlchemy 2.0 async. **Migrations:** Alembic, single linear head.

---

## Tables

25 tables in four groups.

### Tenancy (6)

| Table | Purpose |
|---|---|
| `organizations` | The ownership and billing boundary. `tenant_id` everywhere references this. Carries per-tenant branding and retention overrides |
| `schools` | An institution within an organization |
| `branches` | A campus. Carries a denormalised `organization_id` so a branch can be tenant-filtered without joining through `schools` |
| `memberships` | **Where authority lives.** `(user, organization, role, branch_scope)`. Unique on `(user_id, organization_id)` |
| `invitations` | A pending membership. Stores only `token_hash` |
| `subscriptions` | Plan, status and limits. One per organization. Nothing enforces the limits yet |

### Identity (4) — deliberately **not** tenant-scoped

`users`, `refresh_sessions`, `password_reset_tokens`, `login_attempts`.

A `tenant_id` on `users` would force duplicate accounts, with duplicate passwords, for
anyone working across two organizations — a consultant principal, or head-office staff
covering two schools. Identity is global; authority comes from `memberships`.

`login_attempts` is pre-authentication security telemetry and is intentionally outside
tenancy, since at that point no tenant is known.

### Interview domain (13) — all tenant-scoped

`candidates`, `interviews`, `consent_records`, `recordings`, `stored_documents`,
`processing_jobs`, `transcripts`, `transcript_segments`, `summaries`, `interview_forms`,
`interview_form_field_values`, `interview_reviews`, `audit_events`.

### Templates (2) — tenant-scoped, **nullable on purpose**

`interview_templates`, `interview_template_versions`. `tenant_id IS NULL` means a
platform-provided default that every organization can read. `TenantSession.select()`
returns a tenant's own templates **plus** the shared ones.

---

## Tenancy model

Shared database, shared schema, `tenant_id` on every tenant-owned row, enforced in the
data-access layer. Reasoning and the alternatives considered are in
`MULTI_TENANT_ARCHITECTURE.md`.

`tenant_id` is denormalised onto every row rather than reached through a join. That is
redundant on purpose: it lets every query filter on one indexed column, which is what
makes blanket enforcement cheap enough to apply everywhere and simple enough to audit.

`ondelete="RESTRICT"` on every `tenant_id` foreign key, so an organization that still owns
records cannot be deleted out from under them.

---

## Keys, constraints and indexes

**UUID primary keys** throughout, so an externally exposed identifier reveals nothing about
volume or ordering. A UUID is **not** authorization — every lookup is still tenant-scoped
and permission-checked.

**Foreign keys** with deliberate delete behaviour:

| Behaviour | Where | Why |
|---|---|---|
| `RESTRICT` | candidate and interviewer on `interviews`; `tenant_id` everywhere | Refuse to orphan an interview or empty a live tenant |
| `CASCADE` | recordings, transcripts, summaries, forms under `interviews` | Dependent evidence has no meaning without its interview |
| `SET NULL` | `audit_events.actor_user_id` | Deleting a user must never delete the record of what they did |

**Composite indexes** on real query paths: `ix_interviews_reviewer_queue`,
`ix_processing_job_work`, `ix_processing_job_due`, `ix_membership_lookup`,
`ix_membership_org_role`, `ix_invitation_pending`.

> **Known debt (audit DB-1 follow-up):** the pre-tenancy composite indexes are not yet
> tenant-first. `ix_interviews_reviewer_queue` should become
> `(tenant_id, status, created_at)`, since every production query now filters on tenant
> first. Scheduled for the phase 4 contract migration.

**Unique constraints** preventing duplicate form fields, transcript segments, document
versions, memberships and school/branch names within their parent.

---

## Timestamps

A custom `UTCDateTime` type. Every timestamp is stored and returned timezone-aware in UTC.
Naive datetimes caused the only clock bug found during the audit — an invitation expiry
comparison — and the type exists so that cannot recur.

---

## Append-only audit

`audit_events` cannot be updated or deleted. Enforced by database triggers (migration
`c1d2e3f40004`) and, as a second layer, a SQLAlchemy `before_flush` guard. See
`SECURITY_AUDIT.md`.

---

## Migrations

Linear, single head. Verified `base → head → base → head` on every change.

| Revision | Change |
|---|---|
| `…` (pre-existing) | Initial schema through stored documents |
| `c1d2e3f40001` | Tenancy phase 1 — six tables, nullable `tenant_id` on 15 tables |
| `c1d2e3f40002` | Tenancy phase 2 — backfill to one default organization |
| `c1d2e3f40003` | `legal_hold` on interviews |
| `c1d2e3f40004` | `audit_events` append-only triggers |

**Rules followed:** expand-and-contract for anything breaking; additive and reversible
first; no column dropped or renamed while the old code is running; every migration tested
against a seeded database, not just an empty one.

`AUTO_CREATE_SCHEMA` must be `false` in production — the config validator refuses to boot
otherwise. The test suite uses `create_all`, which is why trigger behaviour is tested
separately against a migrated database.

### Pending: phase 4 (contract)

Not yet run, and gated on the cross-tenant journey tests, which now pass:

1. `ALTER COLUMN tenant_id SET NOT NULL` on the 13 non-shared tenant tables
2. Rebuild composite indexes tenant-first
3. Drop the deprecated `User.role`

This is the only irreversible step in the tenancy work.

---

## Connection handling

Pool size, max overflow, timeout and recycle are all configured (see
`ENVIRONMENT_VARIABLES.md`). `pool_pre_ping` guards against connections killed by a
provider's idle timeout, which matters on Render's free tier.

Row-level security is **not** enabled. The reasoning, and the preconditions that must be
proven first, are in `MULTI_TENANT_ARCHITECTURE.md` §5.
