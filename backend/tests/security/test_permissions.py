"""Permission registry tests (audit finding PART-1, spec section 4).

Authorization used to be `user.role == Role.X` comparisons spread across fourteen
routers. These tests pin the registry that replaces them, and assert both the allowed
AND the denied direction for every role -- a matrix that only checks grants will happily
pass while a role quietly holds everything.
"""

import pytest

from app.models.models import OrgRole, Role
from app.services.permissions import (
    LEGACY_ROLE_TO_ORG_ROLE,
    ROLE_PERMISSIONS,
    Permission,
    has_permission,
    missing_permissions,
    permissions_for,
)


def test_all_six_spec_roles_are_in_the_registry():
    assert set(ROLE_PERMISSIONS) == {r.value for r in OrgRole}


def test_an_unknown_role_gets_nothing():
    """A typo in a role name must fail closed, never open."""
    assert permissions_for("not_a_role") == set()
    assert not has_permission("not_a_role", Permission.CANDIDATE_VIEW)
    assert not has_permission("", Permission.REVIEW_DECIDE)


@pytest.mark.parametrize("role", [r.value for r in OrgRole])
def test_no_role_holds_every_permission(role):
    """Least privilege: if one role holds everything, the registry is decoration."""
    assert permissions_for(role) != set(Permission), f"{role} holds every permission"


# --- the separations that matter --------------------------------------------------


def test_a_reviewer_cannot_rewrite_the_evidence_they_judge():
    """The central integrity property of the whole review workflow."""
    for role in (OrgRole.PRINCIPAL.value, OrgRole.REVIEWER.value):
        assert not has_permission(role, Permission.TRANSCRIPT_EDIT), role
        assert not has_permission(role, Permission.FORM_EDIT), role
        # But they must still be able to READ it, or they cannot review.
        assert has_permission(role, Permission.TRANSCRIPT_VIEW), role


def test_an_interviewer_cannot_approve_their_own_work():
    assert not has_permission(OrgRole.INTERVIEWER.value, Permission.REVIEW_DECIDE)
    assert not has_permission(OrgRole.INTERVIEWER.value, Permission.REVIEW_FINALIZE)
    assert has_permission(OrgRole.INTERVIEWER.value, Permission.INTERVIEW_SUBMIT)


def test_only_a_principal_may_finalize():
    finalizers = {role for role in ROLE_PERMISSIONS if has_permission(role, Permission.REVIEW_FINALIZE)}
    assert finalizers == {OrgRole.PRINCIPAL.value}, finalizers


def test_hr_manages_recruitment_but_takes_no_part_in_the_judgement():
    role = OrgRole.HR_MANAGER.value
    assert has_permission(role, Permission.CANDIDATE_CREATE)
    assert has_permission(role, Permission.INTERVIEW_CREATE)
    assert not has_permission(role, Permission.REVIEW_DECIDE)
    assert not has_permission(role, Permission.TRANSCRIPT_EDIT)
    assert not has_permission(role, Permission.RECORDING_DOWNLOAD)


def test_super_admin_is_platform_authority_not_a_bigger_school_admin():
    """Running the platform does not require reading any school's candidate records."""
    role = OrgRole.SUPER_ADMIN.value
    assert has_permission(role, Permission.PLATFORM_ORGANIZATIONS)
    assert has_permission(role, Permission.PLATFORM_SUBSCRIPTIONS)
    # Deliberately absent: interview content.
    assert not has_permission(role, Permission.CANDIDATE_VIEW)
    assert not has_permission(role, Permission.TRANSCRIPT_VIEW)
    assert not has_permission(role, Permission.REVIEW_DECIDE)
    # Spec section 4: a super admin must not bypass audit requirements, so audit stays
    # visible to them rather than being something they can switch off.
    assert has_permission(role, Permission.AUDIT_VIEW)


def test_only_a_school_admin_manages_the_organization():
    for permission in (
        Permission.ORGANIZATION_SETTINGS,
        Permission.BRANCH_MANAGE,
        Permission.STAFF_MANAGE,
        Permission.RETENTION_MANAGE,
        Permission.TEMPLATE_MANAGE,
    ):
        holders = {role for role in ROLE_PERMISSIONS if has_permission(role, permission)}
        assert holders == {OrgRole.SCHOOL_ADMIN.value}, f"{permission}: {holders}"


def test_only_an_interviewer_conducts_interviews():
    holders = {role for role in ROLE_PERMISSIONS if has_permission(role, Permission.INTERVIEW_CONDUCT)}
    assert holders == {OrgRole.INTERVIEWER.value}, holders


# --- legacy bridge -------------------------------------------------------------------


@pytest.mark.parametrize(("legacy", "expected"), [
    (Role.ADMIN.value, OrgRole.SCHOOL_ADMIN.value),
    (Role.PRINCIPAL.value, OrgRole.PRINCIPAL.value),
    (Role.INTERVIEWER.value, OrgRole.INTERVIEWER.value),
    (Role.REVIEWER.value, OrgRole.REVIEWER.value),
])
def test_legacy_roles_resolve_through_the_bridge(legacy, expected):
    """Both role systems must be honoured while the routers migrate."""
    assert permissions_for(legacy) == ROLE_PERMISSIONS[expected]


def test_legacy_admin_does_not_become_super_admin():
    """Promoting an existing school administrator to platform authority would widen their
    access beyond what they hold today. Mirrors the same decision in the phase 2 backfill."""
    assert LEGACY_ROLE_TO_ORG_ROLE[Role.ADMIN.value] == OrgRole.SCHOOL_ADMIN.value
    assert OrgRole.SUPER_ADMIN.value not in LEGACY_ROLE_TO_ORG_ROLE.values()


def test_legacy_role_maps_agree():
    """Three places map the deprecated role onto OrgRole; they must not drift apart.

    services/permissions.py, services/tenancy.py and migration c1d2e3f40002.
    """
    from app.services.tenancy import LEGACY_ROLE_MAP

    assert LEGACY_ROLE_TO_ORG_ROLE == LEGACY_ROLE_MAP

    import importlib.util
    import pathlib

    migration = pathlib.Path("migrations/versions/c1d2e3f40002_tenancy_phase2_backfill.py")
    spec = importlib.util.spec_from_file_location("backfill", migration)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.ROLE_MAP == LEGACY_ROLE_TO_ORG_ROLE, "the migration's role map has drifted"


def test_missing_permissions_reports_only_what_is_missing():
    required = {Permission.CANDIDATE_VIEW, Permission.REVIEW_FINALIZE}
    missing = missing_permissions(OrgRole.REVIEWER.value, required)
    assert missing == {Permission.REVIEW_FINALIZE}
    assert missing_permissions(OrgRole.PRINCIPAL.value, required) == set()
