"""tenancy phase 1: additive organization, school, branch, membership, invitation, subscription

Phase 1 of the expand-and-contract migration in docs/MULTI_TENANT_ARCHITECTURE.md.

Purely additive and fully reversible:
  - creates the six tenancy tables
  - adds a NULLABLE tenant_id to the 15 tenant-owned tables
  - adds a NULLABLE branch_id to interviews

Existing rows keep tenant_id = NULL and the existing application ignores these columns
entirely, so deploying this changes no behaviour. Phase 2 backfills; phase 4 enforces
NOT NULL, gated on the cross-tenant test suite passing.

Revision ID: c1d2e3f40001
Revises: b7c8d9e10f12
"""
import sqlalchemy as sa
from alembic import op

revision = "c1d2e3f40001"
down_revision = "b7c8d9e10f12"
branch_labels = None
depends_on = None

# The 15 tenant-owned tables. interview_templates and interview_template_versions keep a
# permanently nullable tenant_id: NULL means a platform-provided default template that
# every tenant can read.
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
    "interview_templates",
    "interview_template_versions",
    "interview_forms",
    "interview_form_field_values",
    "interview_reviews",
    "audit_events",
)


def upgrade() -> None:
    op.create_table(
        "organizations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("slug", sa.String(length=100), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("recording_retention_days", sa.Integer(), nullable=True),
        sa.Column("report_retention_days", sa.Integer(), nullable=True),
        sa.Column("logo_storage_key", sa.String(length=500), nullable=True),
        sa.Column("primary_color", sa.String(length=32), nullable=True),
        sa.Column("secondary_color", sa.String(length=32), nullable=True),
        sa.Column("contact_email", sa.String(length=320), nullable=True),
        sa.Column("contact_phone", sa.String(length=64), nullable=True),
        sa.Column("suspended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("slug"),
    )
    op.create_index("ix_organizations_slug", "organizations", ["slug"], unique=True)
    op.create_index("ix_organizations_status", "organizations", ["status"])

    op.create_table(
        "schools",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("code", sa.String(length=64), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "name", name="uq_school_org_name"),
    )
    op.create_index("ix_schools_organization_id", "schools", ["organization_id"])
    op.create_index("ix_schools_is_active", "schools", ["is_active"])

    op.create_table(
        "branches",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("school_id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("address", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["school_id"], ["schools.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("school_id", "name", name="uq_branch_school_name"),
    )
    op.create_index("ix_branches_school_id", "branches", ["school_id"])
    op.create_index("ix_branches_organization_id", "branches", ["organization_id"])
    op.create_index("ix_branches_is_active", "branches", ["is_active"])

    op.create_table(
        "memberships",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("branch_id", sa.Uuid(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("invited_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["branch_id"], ["branches.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["invited_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "organization_id", name="uq_membership_user_org"),
    )
    op.create_index("ix_memberships_user_id", "memberships", ["user_id"])
    op.create_index("ix_memberships_organization_id", "memberships", ["organization_id"])
    op.create_index("ix_memberships_role", "memberships", ["role"])
    op.create_index("ix_memberships_branch_id", "memberships", ["branch_id"])
    op.create_index("ix_memberships_is_active", "memberships", ["is_active"])
    op.create_index("ix_membership_lookup", "memberships", ["user_id", "is_active"])
    op.create_index("ix_membership_org_role", "memberships", ["organization_id", "role", "is_active"])

    op.create_table(
        "invitations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("branch_id", sa.Uuid(), nullable=True),
        sa.Column("token_hash", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("invited_by", sa.Uuid(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["branch_id"], ["branches.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["invited_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_index("ix_invitations_organization_id", "invitations", ["organization_id"])
    op.create_index("ix_invitations_email", "invitations", ["email"])
    op.create_index("ix_invitations_token_hash", "invitations", ["token_hash"], unique=True)
    op.create_index("ix_invitations_status", "invitations", ["status"])
    op.create_index("ix_invitations_expires_at", "invitations", ["expires_at"])
    op.create_index("ix_invitation_pending", "invitations", ["organization_id", "email", "status"])

    op.create_table(
        "subscriptions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("plan", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("seat_limit", sa.Integer(), nullable=True),
        sa.Column("interview_limit_per_month", sa.Integer(), nullable=True),
        sa.Column("storage_limit_bytes", sa.BigInteger(), nullable=True),
        sa.Column("trial_ends_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("current_period_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("grace_period_days", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id"),
    )
    op.create_index("ix_subscriptions_organization_id", "subscriptions", ["organization_id"], unique=True)
    op.create_index("ix_subscriptions_status", "subscriptions", ["status"])

    # Nullable tenant_id on every tenant-owned table. Named FK constraints so phase 4 can
    # alter them deterministically. SQLite cannot ALTER to add a constraint, so the FK is
    # created inside a batch operation, which it rewrites the table to apply.
    for table in TENANT_TABLES:
        with op.batch_alter_table(table) as batch:
            batch.add_column(sa.Column("tenant_id", sa.Uuid(), nullable=True))
            batch.create_foreign_key(
                f"fk_{table}_tenant_id_organizations", "organizations",
                ["tenant_id"], ["id"], ondelete="RESTRICT",
            )
        op.create_index(f"ix_{table}_tenant_id", table, ["tenant_id"])

    with op.batch_alter_table("interviews") as batch:
        batch.add_column(sa.Column("branch_id", sa.Uuid(), nullable=True))
        batch.create_foreign_key(
            "fk_interviews_branch_id_branches", "branches",
            ["branch_id"], ["id"], ondelete="RESTRICT",
        )
    op.create_index("ix_interviews_branch_id", "interviews", ["branch_id"])


def downgrade() -> None:
    op.drop_index("ix_interviews_branch_id", table_name="interviews")
    with op.batch_alter_table("interviews") as batch:
        batch.drop_constraint("fk_interviews_branch_id_branches", type_="foreignkey")
        batch.drop_column("branch_id")

    for table in reversed(TENANT_TABLES):
        op.drop_index(f"ix_{table}_tenant_id", table_name=table)
        with op.batch_alter_table(table) as batch:
            batch.drop_constraint(f"fk_{table}_tenant_id_organizations", type_="foreignkey")
            batch.drop_column("tenant_id")

    op.drop_table("subscriptions")
    op.drop_table("invitations")
    op.drop_table("memberships")
    op.drop_table("branches")
    op.drop_table("schools")
    op.drop_table("organizations")
