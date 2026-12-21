# Backup and Restore

> **⚠️ No restore has ever been performed on this system.**
>
> A backup is not a backup until it has been restored. Everything below is the procedure
> to follow and the state to reach; none of it has been exercised against this
> deployment's data. Treat the current backup position as **unverified**.

---

## Current position (verified 2026-12-21)

| | |
|---|---|
| Database | **None.** The free Render PostgreSQL expired and was deleted. The backend crash-loops on DNS resolution of a host that no longer exists |
| Render free-tier backups | Render's free PostgreSQL offers no point-in-time recovery and is deleted on expiry, taking any snapshots with it |
| Object storage | Cloudflare R2, no lifecycle or versioning rules configured |
| Restore tested | Never |

**The expiry is the finding.** A 30-day clock that deletes the database and its backups is
not a backup strategy. Two options:

1. **A paid Render PostgreSQL instance** — gains daily backups and point-in-time recovery.
2. **An external managed PostgreSQL** (Neon, Supabase) — free tiers that do not expire on
   a 30-day clock. Recommended for the demo, because this has now killed the deployment
   twice.

---

## Objectives (proposed, for sign-off)

| | Target | Rationale |
|---|---|---|
| **RPO** | 24 hours | One day of interview records is recoverable by re-entry; a week is not |
| **RTO** | 4 hours | An exam-season outage spanning more than half a day blocks scheduled interviews |
| Database backup frequency | Daily full, plus WAL if the plan supports it | |
| Backup retention | 30 days | Longer than the recording retention window, so a report can outlive its audio |
| Object storage | R2 versioning + 30-day lifecycle | Protects against accidental deletion, including by the retention worker |

These are proposals. They need the school administrator's agreement, since they imply cost.

---

## Database backup

```bash
# Full logical backup. --no-owner keeps it restorable into a differently-named role.
pg_dump --no-owner --format=custom --file="dps-$(date -u +%Y%m%dT%H%M%SZ).dump" "$DATABASE_URL"
```

Store encrypted, outside the provider holding the primary. A backup in the same account as
the database it protects does not survive losing that account.

## Restore

```bash
# 1. Create an empty target database. NEVER restore over a live one.
createdb dps_restore_check

# 2. Restore.
pg_restore --no-owner --clean --if-exists --dbname=dps_restore_check "dps-<timestamp>.dump"

# 3. Verify schema position.
psql "$RESTORE_URL" -c "SELECT version_num FROM alembic_version;"
#    Must equal the head in backend/migrations/versions.

# 4. Verify tenancy integrity -- every one of these must return 0.
psql "$RESTORE_URL" -c "SELECT count(*) FROM candidates WHERE tenant_id IS NULL;"
psql "$RESTORE_URL" -c "SELECT count(*) FROM interviews WHERE tenant_id IS NULL;"
psql "$RESTORE_URL" -c "SELECT count(*) FROM recordings WHERE tenant_id IS NULL;"

# 5. Verify the audit log survived and is still append-only.
psql "$RESTORE_URL" -c "SELECT count(*) FROM audit_events;"
psql "$RESTORE_URL" -c "UPDATE audit_events SET action='x' WHERE false;"   # must ERROR

# 6. Spot-check that records are intact, not merely present.
psql "$RESTORE_URL" -c "SELECT count(*) FROM interviews WHERE status = 'finalized';"
```

Step 5 matters: the append-only triggers are schema objects, and a restore that omits them
silently removes the audit guarantee.

---

## Object storage

Database and bucket are backed up separately and can therefore diverge. A restore to a
point before a recording was uploaded leaves an object with no row; the reverse leaves a
row pointing at a missing object.

The application handles the second case correctly — the retention purge verifies existence
before acting, and `already_missing` is reported rather than treated as success. **The
first case is not handled:** an object with no row is invisible to the application and will
never be cleaned up.

> **Action item.** After any restore, reconcile the bucket against `recordings.storage_key`
> and `stored_documents.storage_key`. No script exists for this yet.

This also applies now: the retention bug fixed in this cycle may have left orphaned objects
in R2 from any purge run while `STORAGE_PROVIDER=r2`. **The bucket has not been audited.**

---

## What is not covered

- **No automated backup verification.** Nothing checks that a dump is restorable.
- **No restore drill schedule.** It should be quarterly, with results recorded here.
- **No encryption-at-rest key management** for backups, because there are no backups yet.
- **Never run a destructive recovery test against production** (§21). Restore into a fresh
  database and compare.
