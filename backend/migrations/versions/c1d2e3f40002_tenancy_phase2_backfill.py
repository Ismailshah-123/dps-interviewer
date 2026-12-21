"""tenancy phase 2: backfill existing rows to a single default organization

Phase 2 of docs/MULTI_TENANT_ARCHITECTURE.md.

Creates one organization, one school and one "Main" branch, then attributes every
pre-existing row to it and gives every existing user a Membership derived from the
deprecated global User.role.

Idempotent: re-running attributes only rows that are still NULL, so a partial run can be
resumed. Rows are updated in batches so a large table does not hold one long transaction.

Reversible: downgrade clears the backfilled values and removes only the rows this
migration created, identified by the organization slug.

Safe on an empty database: with no rows to attribute it still creates the default
organization, so a fresh deployment lands in the same shape as a migrated one.

Note on UUID binding: these statements use lightweight sa.table() definitions with typed
columns rather than raw sa.text(). Raw text gives SQLAlchemy no type information, so a
Python UUID fails to bind on SQLite ("type 'UUID' is not supported") while working on
PostgreSQL+asyncpg. Typed columns let the dialect adapt, so one migration serves both.

Revision ID: c1d2e3f40002
Revises: c1d2e3f40001
"""
import os
import uuid
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision = "c1d2e3f40002"
down_revision = "c1d2e3f40001"
branch_labels = None
depends_on = None

DEFAULT_SLUG = os.environ.get("DEFAULT_ORGANIZATION_SLUG", "dps")
DEFAULT_ORG_NAME = os.environ.get("DEFAULT_ORGANIZATION_NAME", "Delhi Public School")
DEFAULT_SCHOOL_NAME = os.environ.get("DEFAULT_SCHOOL_NAME", DEFAULT_ORG_NAME)
DEFAULT_BRANCH_NAME = os.environ.get("DEFAULT_BRANCH_NAME", "Main")

BATCH_SIZE = 500

TENANT_TABLES = (
    "candidates",
    "interviews",
    "consent_records",
    "recordings",
    "stored_documents",
    "processing_jobs",
    "transcripts",
    "transcript_segments",
    "summaries",
    "interview_forms",
    "interview_form_field_values",
    "interview_reviews",
    "audit_events",
)

# interview_templates and interview_template_versions are intentionally excluded:
# tenant_id NULL there means a platform-provided default template that every tenant
# reads. Attributing the seeded DPS template to one organization would hide it from
# every future organization.

# The deprecated global User.role mapped onto OrgRole. "administrator" becomes
# school_admin rather than super_admin: super_admin is platform-level authority over all
# organizations, and silently promoting an existing school administrator to it would
# widen their access beyond what they hold today.
ROLE_MAP = {
    "administrator": "school_admin",
    "principal": "principal",
    "interviewer": "interviewer",
    "reviewer": "reviewer",
}
FALLBACK_ROLE = "interviewer"

_TS = sa.DateTime(timezone=True)

organizations = sa.table(
    "organizations",
    sa.column("id", sa.Uuid()), sa.column("name", sa.String()), sa.column("slug", sa.String()),
    sa.column("status", sa.String()), sa.column("created_at", _TS), sa.column("updated_at", _TS),
)
schools = sa.table(
    "schools",
    sa.column("id", sa.Uuid()), sa.column("organization_id", sa.Uuid()), sa.column("name", sa.String()),
    sa.column("is_active", sa.Boolean()), sa.column("created_at", _TS), sa.column("updated_at", _TS),
)
branches = sa.table(
    "branches",
    sa.column("id", sa.Uuid()), sa.column("school_id", sa.Uuid()), sa.column("organization_id", sa.Uuid()),
    sa.column("name", sa.String()), sa.column("is_active", sa.Boolean()),
    sa.column("created_at", _TS), sa.column("updated_at", _TS),
)
memberships = sa.table(
    "memberships",
    sa.column("id", sa.Uuid()), sa.column("user_id", sa.Uuid()), sa.column("organization_id", sa.Uuid()),
    sa.column("role", sa.String()), sa.column("is_active", sa.Boolean()),
    sa.column("created_at", _TS), sa.column("updated_at", _TS),
)
subscriptions = sa.table(
    "subscriptions",
    sa.column("id", sa.Uuid()), sa.column("organization_id", sa.Uuid()), sa.column("plan", sa.String()),
    sa.column("status", sa.String()), sa.column("grace_period_days", sa.Integer()),
    sa.column("created_at", _TS), sa.column("updated_at", _TS),
)
users = sa.table("users", sa.column("id", sa.Uuid()), sa.column("role", sa.String()))
interviews = sa.table("interviews", sa.column("id", sa.Uuid()), sa.column("branch_id", sa.Uuid()),
                      sa.column("tenant_id", sa.Uuid()))


def _tenant_table(name):
    return sa.table(name, sa.column("id", sa.Uuid()), sa.column("tenant_id", sa.Uuid()))


def _batched_update(bind, table, column, value, limit=BATCH_SIZE):
    """Set column on rows where it is NULL, in batches, until none remain."""
    total = 0
    while True:
        subq = sa.select(table.c.id).where(column.is_(None)).limit(limit).scalar_subquery()
        result = bind.execute(table.update().where(table.c.id.in_(subq)).values({column: value}))
        if not result.rowcount:
            return total
        total += result.rowcount


def upgrade() -> None:
    bind = op.get_bind()
    now = datetime.now(UTC)

    org_id = bind.execute(
        sa.select(organizations.c.id).where(organizations.c.slug == DEFAULT_SLUG)
    ).scalar()
    if org_id is None:
        org_id = uuid.uuid4()
        bind.execute(organizations.insert().values(
            id=org_id, name=DEFAULT_ORG_NAME, slug=DEFAULT_SLUG, status="active",
            created_at=now, updated_at=now,
        ))

    school_id = bind.execute(
        sa.select(schools.c.id).where(
            schools.c.organization_id == org_id, schools.c.name == DEFAULT_SCHOOL_NAME)
    ).scalar()
    if school_id is None:
        school_id = uuid.uuid4()
        bind.execute(schools.insert().values(
            id=school_id, organization_id=org_id, name=DEFAULT_SCHOOL_NAME,
            is_active=True, created_at=now, updated_at=now,
        ))

    branch_id = bind.execute(
        sa.select(branches.c.id).where(
            branches.c.school_id == school_id, branches.c.name == DEFAULT_BRANCH_NAME)
    ).scalar()
    if branch_id is None:
        branch_id = uuid.uuid4()
        bind.execute(branches.insert().values(
            id=branch_id, school_id=school_id, organization_id=org_id, name=DEFAULT_BRANCH_NAME,
            is_active=True, created_at=now, updated_at=now,
        ))

    if not bind.execute(
        sa.select(subscriptions.c.id).where(subscriptions.c.organization_id == org_id)
    ).scalar():
        bind.execute(subscriptions.insert().values(
            id=uuid.uuid4(), organization_id=org_id, plan="institution", status="active",
            grace_period_days=14, created_at=now, updated_at=now,
        ))

    for name in TENANT_TABLES:
        table = _tenant_table(name)
        _batched_update(bind, table, table.c.tenant_id, org_id)

    _batched_update(bind, interviews, interviews.c.branch_id, branch_id)

    existing = {
        row[0] for row in bind.execute(
            sa.select(memberships.c.user_id).where(memberships.c.organization_id == org_id)
        ).fetchall()
    }
    rows = bind.execute(sa.select(users.c.id, users.c.role)).fetchall()
    new_members = [
        {
            "id": uuid.uuid4(), "user_id": user_id, "organization_id": org_id,
            "role": ROLE_MAP.get(legacy_role, FALLBACK_ROLE),
            "is_active": True, "created_at": now, "updated_at": now,
        }
        for user_id, legacy_role in rows
        if user_id not in existing
    ]
    if new_members:
        bind.execute(memberships.insert(), new_members)


def downgrade() -> None:
    """Clear the backfill and remove only what this migration created."""
    bind = op.get_bind()

    org_id = bind.execute(
        sa.select(organizations.c.id).where(organizations.c.slug == DEFAULT_SLUG)
    ).scalar()
    if org_id is None:
        return

    bind.execute(interviews.update().where(interviews.c.tenant_id == org_id).values(branch_id=None))
    for name in TENANT_TABLES:
        table = _tenant_table(name)
        bind.execute(table.update().where(table.c.tenant_id == org_id).values(tenant_id=None))

    bind.execute(memberships.delete().where(memberships.c.organization_id == org_id))
    bind.execute(subscriptions.delete().where(subscriptions.c.organization_id == org_id))
    bind.execute(branches.delete().where(branches.c.organization_id == org_id))
    bind.execute(schools.delete().where(schools.c.organization_id == org_id))
    bind.execute(organizations.delete().where(organizations.c.id == org_id))
