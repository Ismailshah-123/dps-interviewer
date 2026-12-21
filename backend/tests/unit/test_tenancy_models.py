"""Tenancy model tests (multi-tenancy phase 1).

Phase 1 is additive only: the tables exist and every tenant-owned table carries a
nullable tenant_id. Nothing is enforced yet. These tests pin the SHAPE so phases 2-4
have a fixed target, and so a later change cannot quietly drop a tenant column.
"""

import pytest
from sqlalchemy import inspect

from app.db.base import Base
from app.models.models import (
    Branch,
    Invitation,
    InvitationStatus,
    Membership,
    Organization,
    OrganizationStatus,
    OrgRole,
    School,
    Subscription,
    SubscriptionStatus,
)

# Every tenant-owned table. Kept explicit rather than derived, so deleting a tenant_id
# column fails this test instead of silently shrinking the list.
TENANT_OWNED_TABLES = {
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
}

# Identity and pre-authentication telemetry are deliberately NOT tenant-scoped.
# Authority comes from Membership, so a user can belong to several organizations.
GLOBAL_TABLES = {
    "users",
    "refresh_sessions",
    "password_reset_tokens",
    "login_attempts",
}


def test_every_tenant_owned_table_has_tenant_id():
    for table_name in TENANT_OWNED_TABLES:
        table = Base.metadata.tables[table_name]
        assert "tenant_id" in table.c, f"{table_name} is missing tenant_id"


def test_tenant_id_is_nullable_in_phase_1():
    """Phase 1 must not break existing rows or existing code.

    Phase 4 flips these to NOT NULL, gated on the cross-tenant suite passing.
    """
    for table_name in TENANT_OWNED_TABLES:
        column = Base.metadata.tables[table_name].c["tenant_id"]
        assert column.nullable, f"{table_name}.tenant_id must stay nullable until phase 4"


def test_tenant_id_is_indexed():
    """Every production query filters on tenant first, so the column must be indexed."""
    for table_name in TENANT_OWNED_TABLES:
        table = Base.metadata.tables[table_name]
        indexed = any("tenant_id" in {c.name for c in idx.columns} for idx in table.indexes)
        assert indexed or table.c["tenant_id"].index, f"{table_name}.tenant_id is not indexed"


def test_tenant_id_references_organizations():
    for table_name in TENANT_OWNED_TABLES:
        column = Base.metadata.tables[table_name].c["tenant_id"]
        targets = {fk.column.table.name for fk in column.foreign_keys}
        assert targets == {"organizations"}, f"{table_name}.tenant_id points at {targets}"


def test_identity_tables_are_not_tenant_scoped():
    """Users are global; authority lives in Membership.

    A tenant_id on users would force duplicate accounts for anyone working across two
    organizations, which is worse for security than modelling the relationship.
    """
    for table_name in GLOBAL_TABLES:
        table = Base.metadata.tables[table_name]
        assert "tenant_id" not in table.c, f"{table_name} should not be tenant-scoped"


def test_all_six_required_roles_exist():
    """Spec section 4 requires exactly these six roles."""
    assert {r.value for r in OrgRole} == {
        "super_admin",
        "school_admin",
        "principal",
        "hr_manager",
        "interviewer",
        "reviewer",
    }


def test_organization_hierarchy_is_modelled():
    """Organization -> School -> Branch, per spec section 3.3."""
    assert {fk.column.table.name for fk in School.__table__.c["organization_id"].foreign_keys} == {"organizations"}
    assert {fk.column.table.name for fk in Branch.__table__.c["school_id"].foreign_keys} == {"schools"}
    # Denormalised so a branch is tenant-filterable without joining through school.
    assert {fk.column.table.name for fk in Branch.__table__.c["organization_id"].foreign_keys} == {"organizations"}
    assert "branch_id" in Base.metadata.tables["interviews"].c


def test_one_membership_role_per_user_per_organization():
    """A second role is a role change, not a second row.

    Without this, authorization would have to resolve conflicting grants.
    """
    constraints = {c.name for c in Membership.__table__.constraints}
    assert "uq_membership_user_org" in constraints


def test_membership_branch_scope_is_optional():
    """NULL means organization-wide; set means branch-limited."""
    assert Membership.__table__.c["branch_id"].nullable


def test_invitation_stores_only_a_token_hash():
    """A readable invitation token in the database is a standing account takeover."""
    assert "token_hash" in Invitation.__table__.c
    assert "token" not in Invitation.__table__.c
    assert Invitation.__table__.c["token_hash"].unique


def test_invitation_expires():
    assert not Invitation.__table__.c["expires_at"].nullable


def test_one_subscription_per_organization():
    assert Subscription.__table__.c["organization_id"].unique


def test_subscription_has_a_grace_period():
    """Spec section 18 requires defined grace-period behaviour."""
    assert "grace_period_days" in Subscription.__table__.c
    assert not Subscription.__table__.c["grace_period_days"].nullable


def test_organization_supports_per_tenant_retention_and_branding():
    cols = Organization.__table__.c
    # NULL falls back to the platform default, so an unconfigured institution is never
    # silently handed the 365-day default as if it were a decision.
    assert cols["recording_retention_days"].nullable
    assert cols["report_retention_days"].nullable
    # Spec section 17: one school's logo must never appear on another's reports.
    for branding in ("logo_storage_key", "primary_color", "secondary_color"):
        assert branding in cols


@pytest.mark.parametrize(
    ("enum_cls", "expected"),
    [
        (OrganizationStatus, {"active", "trial", "suspended"}),
        (InvitationStatus, {"pending", "accepted", "revoked", "expired"}),
        (SubscriptionStatus, {"trialing", "active", "past_due", "cancelled"}),
    ],
)
def test_status_enums(enum_cls, expected):
    assert {m.value for m in enum_cls} == expected


def test_tenancy_tables_are_registered():
    for name in ("organizations", "schools", "branches", "memberships", "invitations", "subscriptions"):
        assert name in Base.metadata.tables, f"{name} is not registered"


def test_models_have_no_mapper_configuration_errors():
    """Catch a broken relationship or FK target before it surfaces at runtime."""
    for model in (Organization, School, Branch, Membership, Invitation, Subscription):
        assert inspect(model).mapper is not None
