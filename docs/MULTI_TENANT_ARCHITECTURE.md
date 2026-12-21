# Multi-Tenant Architecture — Design

**Status:** Design for review. **No code has been written against this yet.**
**Date:** 2026-12-21
**Baseline:** commit `4432946`, where tenancy does not exist (0 matches for organization / tenant / school_id / branch_id / membership / subscription across 103 Python and 60 TS/TSX files).
**Related:** `PRODUCTION_READINESS_AUDIT.md` findings MISS-1, SEC-1, DB-1, QA-2.

---

## 1. Why this is a design document and not a pull request

Adding tenancy touches all 17 tables, all 14 routers, the storage layer, the job queue and the frontend. A partial implementation is **more dangerous than none**, because the system looks isolated while it is not — one missed `WHERE tenant_id = ?` is a cross-school data leak, and nobody notices until a principal sees another school's candidate.

So this is reviewed first, implemented second, in the phased order in §9. The existing single-school deployment must keep working throughout.

---

## 2. Tenancy model: shared database, shared schema, enforced row scoping

Three options were considered against the actual constraints — Render-hosted PostgreSQL, a small operations team, and an existing live deployment with real records.

| Option | Isolation | Verdict |
|---|---|---|
| Database per tenant | Strongest | **Rejected.** Migration fan-out across N databases, N connection pools on a small Render plan, no realistic path from the existing single database |
| Schema per tenant | Strong | **Rejected.** `search_path` juggling interacts badly with async connection pooling — the same hazard the assignment warns about for RLS, and harder to test |
| **Shared schema, `tenant_id` on every row, enforced in the data-access layer, RLS as a later second layer** | Adequate when enforced centrally and tested | **Chosen** |

The chosen option is only adequate **if enforcement is structural rather than per-query discipline**. §5 is how that is achieved; §8 is how it is proven.

---

## 3. Entities

```
Organization            the billing and ownership boundary; one customer
  └── School            an institution; most organizations have exactly one
        └── Branch      a campus; every school gets a "Main" branch on migration
              └── Department   (optional, deferred — not in phase 1)

User                    a person; a LOGIN, globally unique by email
Membership              (user, organization, role, branch_scope) — the join that grants access
Invitation              a pending membership, token-based
Subscription            plan, seats, limits, status (schema only in phase 1; see §10)
```

### Why `Membership` and not `User.organization_id`

A user may legitimately belong to more than one organization — a consultant principal, a head-office administrator covering two schools, or DPS staff supporting a customer. Putting `organization_id` on `User` forces duplicate accounts with duplicate passwords, which is worse for security than modelling the relationship properly.

`User` therefore holds identity only. All authority lives in `Membership`. The current global `User.role` column is **retained but deprecated** during migration (§9) and dropped only in the contract phase.

### Branch scoping

`Membership.branch_scope` is `null` for organization-wide access, or a branch ID for branch-limited access. A branch-scoped interviewer sees only their campus. This satisfies spec §3.3 without a separate permission table per branch.

---

## 4. Which tables get `tenant_id`

`tenant_id` denormalises `organization_id` onto every tenant-owned row. It is redundant with the join path on purpose: it lets every query filter on one indexed column without a join, which is what makes blanket enforcement cheap and auditable.

| Table | `tenant_id` | Note |
|---|---|---|
| `candidates` | ✅ | |
| `interviews` | ✅ | also gains `branch_id` |
| `recordings` | ✅ | storage key gains a tenant prefix (§6) |
| `transcripts` | ✅ | |
| `transcript_segments` | ✅ | denormalised from transcript, so segment queries need no join |
| `summaries` | ✅ | |
| `stored_documents` | ✅ | |
| `interview_forms` | ✅ | |
| `interview_form_field_values` | ✅ | denormalised from form |
| `interview_reviews` | ✅ | |
| `consent_records` | ✅ | |
| `processing_jobs` | ✅ | **essential** — a job must never touch another tenant's resources |
| `audit_events` | ✅ | |
| `interview_templates` | ✅ nullable | `null` = platform-provided default template, readable by all |
| `interview_template_versions` | ✅ nullable | same |
| `users` | ❌ | identity is global; authority comes from `Membership` |
| `refresh_sessions` | ❌ | belongs to the user, not a tenant |
| `password_reset_tokens` | ❌ | same |
| `login_attempts` | ❌ | security telemetry, deliberately pre-authentication |

Every `tenant_id` column is indexed, and existing composite indexes are rebuilt **tenant-first** — `ix_interviews_reviewer_queue` becomes `(tenant_id, status, created_at)` — because every production query will filter on tenant first.

---

## 5. Enforcement: structural, not per-query

Three layers. The first is the one that matters.

### Layer 1 — a tenant-scoped session the routers cannot bypass

Routers stop receiving a raw `AsyncSession`. They receive a `TenantSession` that carries the resolved tenant and refuses unscoped access to tenant-owned models.

```python
# app/db/tenant_session.py  (sketch)

class TenantSession:
    """An AsyncSession bound to one tenant.

    get()/list() on a tenant-owned model inject the tenant filter. There is no code
    path through this class that reads another tenant's row, so isolation does not
    depend on each router remembering to filter.
    """

    def __init__(self, session: AsyncSession, tenant_id: UUID, membership: Membership):
        self._session = session
        self.tenant_id = tenant_id
        self.membership = membership

    async def get_owned(self, model, pk):
        if not hasattr(model, "tenant_id"):
            raise TypeError(f"{model.__name__} is not tenant-owned; use session_unscoped()")
        row = await self._session.get(model, pk)
        # A wrong-tenant row is reported as absent, never as forbidden: a 403 would
        # confirm the record exists, which leaks across the boundary by itself.
        if row is None or row.tenant_id != self.tenant_id:
            return None
        return row

    def select_owned(self, model):
        return select(model).where(model.tenant_id == self.tenant_id)
```

Resolution order for the active tenant, in `api/deps.py`:

1. `tenant_id` claim in the access token, set at login.
2. If the user holds exactly one membership, that one.
3. If several and no claim, `409` asking the client to select an organization.

**404, not 403, for a wrong-tenant resource.** Returning 403 tells the caller the ID exists in some other school — an enumeration oracle. The existing `assert_interview_access` already does this correctly for interviewers; the pattern extends.

### Layer 2 — a guard that fails the build, not the request

A test walks every SQLAlchemy model with a `tenant_id` column and every router module, asserting no router issues a bare `select(Model)` or `session.get(Model, ...)` for a tenant-owned model. A new endpoint written the old way fails CI rather than leaking in production. This is what turns "we filter everywhere" from a habit into an invariant.

### Layer 3 — PostgreSQL Row-Level Security, later and carefully

RLS is a genuine second net, and the assignment is right to warn about it: `SET LOCAL app.tenant_id` is transaction-scoped, and with SQLAlchemy's async pool a connection returned to the pool carrying a stale GUC would apply the wrong tenant's policy.

**Therefore RLS is not in phase 1.** It is added only after:
- a `SET LOCAL` is issued inside the same transaction as every query, verified by an integration test that interleaves two tenants' requests across a pool of size 1;
- a test proves a pooled connection cannot retain a previous request's `tenant_id`;
- the application role is confirmed to be non-`BYPASSRLS` (table owners bypass RLS by default — a classic silent no-op).

Until then, Layers 1 and 2 are the enforcement, and they are tested.

---

## 6. Tenant-aware storage

Object keys gain a mandatory tenant prefix, per spec §9:

```
tenant/{tenant_id}/candidates/{candidate_id}/interviews/{interview_id}/
    recordings/{recording_id}.{ext}
    transcripts/{transcript_id}.json
    reports/{document_id}.pdf
```

**The prefix is organisation, not authorisation.** Every read and write still passes backend authorisation first; the path merely makes a mis-scoped access obvious in bucket listings and makes per-tenant lifecycle rules possible. `get_storage()` is wrapped so the tenant prefix is applied centrally and a key without one is rejected.

Existing objects keep their current keys. The `recordings.storage_key` column already holds the full key, so old and new coexist; a backfill job can re-key lazily, or never — correctness does not depend on it.

---

## 7. Tenant-aware background jobs

`processing_jobs` gains `tenant_id`, set at enqueue from the enqueuing request's tenant. The worker:

- loads the job, then opens a `TenantSession` bound to **the job's** `tenant_id`, so a job physically cannot read another tenant's rows through the same guard the API uses;
- includes `tenant_id` in every structured log line and in the `idempotency_key`, so one tenant's retry can never collide with another's;
- counts queue depth and failures per tenant, so one school's Groq outage is visible as theirs.

Plan limits (§10) are checked at **enqueue**, never mid-job: spec §18 is explicit that an active interview must not be interrupted by a billing check.

---

## 8. Cross-tenant security tests

This is the acceptance gate for the whole phase. Spec §25 Journey E, applied to every tenant-owned resource.

Fixture: two full organizations — School A and School B — each with an administrator, a principal, an interviewer and a complete interview (candidate → recording → transcript → summary → form → review → PDF).

For each resource below, a School A user presents School B's ID and must receive **404**:

| Resource | Endpoint |
|---|---|
| Candidate | `GET /candidates/{id}`, `PATCH`, `DELETE` |
| Interview | `GET /interviews/{id}`, status transitions |
| Recording | `GET /recordings/{id}`, download |
| Transcript | `GET /transcripts/{id}`, segment correction |
| Summary | `GET /summaries/{id}` |
| Form | `GET /forms/{id}`, field update |
| Review | `POST /reviews/{id}/approve`, `/reject`, `/request-correction` |
| PDF | `GET /documents/{id}/download` |
| User | `GET /users/{id}`, role change, deactivation |
| Audit | `GET /admin/audit?resource_id=...` |
| Job | `POST /admin/jobs/{id}/retry` |

Plus:

- **List endpoints leak nothing** — School A's `GET /candidates` never contains a School B row, including at page boundaries and under every filter and sort combination.
- **Privilege escalation** — a School A administrator cannot grant themselves a membership in School B.
- **Token confusion** — an access token carrying a `tenant_id` the user holds no membership for is rejected.
- **Storage** — a presigned URL for School B's object is not issued to a School A user.
- **Worker** — a job row manually re-pointed at another tenant's interview fails rather than processing it.
- **Branding** — School A's logo never renders on a School B PDF (spec §17).

These tests are written **before** the tenant columns are made non-nullable, so the migration's final step is gated on them passing.

---

## 9. Migration: expand and contract

The live deployment holds real interviews. Nothing below drops or renames a column while the old code is running.

**Phase 1 — Expand (additive, zero downtime, reversible)**
1. Create `organizations`, `schools`, `branches`, `memberships`, `invitations`, `subscriptions`.
2. Add **nullable** `tenant_id` to the 15 tables in §4; add nullable `branch_id` to `interviews`.
3. Deploy. Old code ignores the new columns entirely. **Fully reversible to here.**

**Phase 2 — Backfill**
4. Create one organization, "Delhi Public School", with one school and one "Main" branch.
5. Set `tenant_id` to that organization on every existing row, in batches.
6. Create a `Membership` for every existing user, mapping the deprecated `User.role` to the new role.
7. Verify: `SELECT count(*) FROM <table> WHERE tenant_id IS NULL` returns 0 for all 15 tables.

**Phase 3 — Enforce**
8. Introduce `TenantSession`; convert routers module by module behind a `TENANCY_ENFORCED` feature flag.
9. Add the Layer 2 CI guard.
10. Write and pass the §8 test suite.
11. Add tenant prefixes to new storage writes.

**Phase 4 — Contract (only once §8 is green)**
12. `ALTER COLUMN tenant_id SET NOT NULL` on all 15 tables.
13. Rebuild composite indexes tenant-first.
14. Drop the deprecated `User.role`.
15. Remove the feature flag.

**Phase 5 — Defence in depth**
16. RLS, subject to the §5 Layer 3 preconditions.

Each phase is a separate reviewable PR. Phase 4 is the only irreversible one, and it is gated on tests rather than judgement.

---

## 10. Subscriptions: schema now, enforcement later, billing much later

Spec §18 says not to add payment complexity before the core is reliable, and that is right. Phase 1 creates the `subscriptions` table and records seat, interview and storage limits. Nothing enforces them yet, and no payment provider is integrated.

When enforcement arrives it is server-side only — a frontend plan value is never trusted — checked at enqueue and at invitation, with an explicit grace period, and never mid-interview.

---

## 11. Open questions for you

| # | Question | Why it changes the design |
|---|---|---|
| Q1 | Will one organization ever hold more than one school, or is organization-to-school always 1:1? | If always 1:1, `School` collapses into `Organization` and the model gets simpler. I have kept them separate because your spec's hierarchy shows branches under schools |
| Q2 | Should DPS head office see across all branches of all its schools? | Decides whether `Membership.branch_scope = null` means "all branches of one school" or "everything in the organization" |
| Q3 | Can one person hold memberships in two organizations? | If never, `User.organization_id` would be simpler — but it is hard to reverse later, so I have assumed yes |
| Q4 | Are interview templates shared platform-wide, or private per school? | Currently modelled as nullable `tenant_id`: `null` = shared default, set = school-private. Confirm |
| Q5 | Is the live deployment's data worth preserving, or can we start clean? | A clean start removes phases 2 and 4 entirely and saves substantial risk. If the existing interviews are test data, say so and this gets much shorter |

**Q5 is the one that most changes the amount of work.** If the current records are demo data, this becomes a far smaller and safer job.
