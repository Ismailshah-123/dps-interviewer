"""Central permission registry.

Audit finding PART-1: authorization was a set of `user.role == Role.X` comparisons spread
across fourteen routers, against four roles where the spec requires six. Adding a role
meant editing every call site, and "avoid scattered role-name checks" (spec section 4)
could not be satisfied by more of the same.

The registry inverts that. Endpoints declare the PERMISSION they need; roles are mapped to
permissions in exactly one place. Adding Super Admin or HR Manager becomes a change to this
table rather than a sweep through the routers.

Permissions are named for the action, not the endpoint, so one permission can guard
several routes and a route's URL can change without touching authorization.

Authority comes from Membership.role (an OrgRole), not the deprecated global User.role.
The legacy mapping below exists only so both can be honoured while routers migrate.
"""

from enum import StrEnum

from app.models.models import OrgRole, Role


class Permission(StrEnum):
    # Candidates
    CANDIDATE_VIEW = "candidate:view"
    CANDIDATE_CREATE = "candidate:create"
    CANDIDATE_EDIT = "candidate:edit"

    # Interviews
    INTERVIEW_VIEW = "interview:view"
    INTERVIEW_CREATE = "interview:create"
    INTERVIEW_EDIT = "interview:edit"
    INTERVIEW_CONDUCT = "interview:conduct"
    INTERVIEW_SUBMIT = "interview:submit"

    # Evidence
    RECORDING_UPLOAD = "recording:upload"
    RECORDING_DOWNLOAD = "recording:download"
    TRANSCRIPT_VIEW = "transcript:view"
    TRANSCRIPT_EDIT = "transcript:edit"
    FORM_EDIT = "form:edit"

    # Review
    REVIEW_VIEW = "review:view"
    REVIEW_DECIDE = "review:decide"
    REVIEW_FINALIZE = "review:finalize"

    # Reports
    REPORT_VIEW = "report:view"
    REPORT_DOWNLOAD = "report:download"

    # Staff and organization
    STAFF_VIEW = "staff:view"
    STAFF_INVITE = "staff:invite"
    STAFF_MANAGE = "staff:manage"
    BRANCH_MANAGE = "branch:manage"
    ORGANIZATION_SETTINGS = "organization:settings"
    TEMPLATE_MANAGE = "template:manage"
    RETENTION_MANAGE = "retention:manage"

    # Oversight
    AUDIT_VIEW = "audit:view"
    ANALYTICS_VIEW = "analytics:view"
    JOB_MANAGE = "job:manage"
    STORAGE_VIEW = "storage:view"

    # Platform (super admin only)
    PLATFORM_ORGANIZATIONS = "platform:organizations"
    PLATFORM_SUBSCRIPTIONS = "platform:subscriptions"
    PLATFORM_HEALTH = "platform:health"


# Spec section 4, role by role. Each set is the complete authority of that role; there is
# no implicit inheritance, because an inheritance chain makes it hard to answer "what
# exactly can a principal do?" without tracing the chain.
_SCHOOL_ADMIN: set[Permission] = {
    Permission.CANDIDATE_VIEW, Permission.CANDIDATE_CREATE, Permission.CANDIDATE_EDIT,
    Permission.INTERVIEW_VIEW, Permission.INTERVIEW_CREATE, Permission.INTERVIEW_EDIT,
    Permission.RECORDING_UPLOAD, Permission.RECORDING_DOWNLOAD,
    Permission.TRANSCRIPT_VIEW,
    Permission.REVIEW_VIEW,
    Permission.REPORT_VIEW, Permission.REPORT_DOWNLOAD,
    Permission.STAFF_VIEW, Permission.STAFF_INVITE, Permission.STAFF_MANAGE,
    Permission.BRANCH_MANAGE, Permission.ORGANIZATION_SETTINGS,
    Permission.TEMPLATE_MANAGE, Permission.RETENTION_MANAGE,
    Permission.AUDIT_VIEW, Permission.ANALYTICS_VIEW,
    Permission.JOB_MANAGE, Permission.STORAGE_VIEW,
}

# A principal reviews and decides. Deliberately NOT given TRANSCRIPT_EDIT or FORM_EDIT:
# the reviewer must not be able to rewrite the evidence they are judging.
_PRINCIPAL: set[Permission] = {
    Permission.CANDIDATE_VIEW,
    Permission.INTERVIEW_VIEW,
    Permission.RECORDING_DOWNLOAD,
    Permission.TRANSCRIPT_VIEW,
    Permission.REVIEW_VIEW, Permission.REVIEW_DECIDE, Permission.REVIEW_FINALIZE,
    Permission.REPORT_VIEW, Permission.REPORT_DOWNLOAD,
    Permission.ANALYTICS_VIEW,
}

# HR runs recruitment: candidates and scheduling, but no part in the judgement.
_HR_MANAGER: set[Permission] = {
    Permission.CANDIDATE_VIEW, Permission.CANDIDATE_CREATE, Permission.CANDIDATE_EDIT,
    Permission.INTERVIEW_VIEW, Permission.INTERVIEW_CREATE, Permission.INTERVIEW_EDIT,
    Permission.REPORT_VIEW,
    Permission.STAFF_VIEW,
    Permission.ANALYTICS_VIEW,
}

_INTERVIEWER: set[Permission] = {
    Permission.CANDIDATE_VIEW,
    Permission.INTERVIEW_VIEW, Permission.INTERVIEW_CONDUCT, Permission.INTERVIEW_SUBMIT,
    Permission.RECORDING_UPLOAD, Permission.RECORDING_DOWNLOAD,
    Permission.TRANSCRIPT_VIEW, Permission.TRANSCRIPT_EDIT,
    Permission.FORM_EDIT,
    Permission.REPORT_VIEW,
}

# A reviewer sees only what they were assigned and may decide within it. No finalize:
# closing the record is the principal's act.
_REVIEWER: set[Permission] = {
    Permission.CANDIDATE_VIEW,
    Permission.INTERVIEW_VIEW,
    Permission.TRANSCRIPT_VIEW,
    Permission.REVIEW_VIEW, Permission.REVIEW_DECIDE,
    Permission.REPORT_VIEW,
}

# Super Admin is PLATFORM authority, not a bigger school administrator. It deliberately
# does NOT carry the interview-content permissions: operating the platform does not
# require reading any school's candidate records, and spec section 4 states a super admin
# must not bypass audit requirements.
_SUPER_ADMIN: set[Permission] = {
    Permission.PLATFORM_ORGANIZATIONS,
    Permission.PLATFORM_SUBSCRIPTIONS,
    Permission.PLATFORM_HEALTH,
    Permission.AUDIT_VIEW,
    Permission.JOB_MANAGE,
    Permission.STORAGE_VIEW,
}

ROLE_PERMISSIONS: dict[str, set[Permission]] = {
    OrgRole.SUPER_ADMIN.value: _SUPER_ADMIN,
    OrgRole.SCHOOL_ADMIN.value: _SCHOOL_ADMIN,
    OrgRole.PRINCIPAL.value: _PRINCIPAL,
    OrgRole.HR_MANAGER.value: _HR_MANAGER,
    OrgRole.INTERVIEWER.value: _INTERVIEWER,
    OrgRole.REVIEWER.value: _REVIEWER,
}

# The deprecated global User.role mapped onto OrgRole, so both can be honoured while the
# routers migrate. Mirrors LEGACY_ROLE_MAP in services/tenancy.py and ROLE_MAP in
# migration c1d2e3f40002; test_legacy_role_maps_agree keeps the three in step.
LEGACY_ROLE_TO_ORG_ROLE: dict[str, str] = {
    Role.ADMIN.value: OrgRole.SCHOOL_ADMIN.value,
    Role.PRINCIPAL.value: OrgRole.PRINCIPAL.value,
    Role.INTERVIEWER.value: OrgRole.INTERVIEWER.value,
    Role.REVIEWER.value: OrgRole.REVIEWER.value,
}


def permissions_for(role: str) -> set[Permission]:
    """Every permission a role holds. Unknown roles get nothing, never everything."""
    if role in ROLE_PERMISSIONS:
        return ROLE_PERMISSIONS[role]
    mapped = LEGACY_ROLE_TO_ORG_ROLE.get(role)
    if mapped is not None:
        return ROLE_PERMISSIONS[mapped]
    return set()


def has_permission(role: str, permission: Permission) -> bool:
    return permission in permissions_for(role)


def missing_permissions(role: str, required: set[Permission]) -> set[Permission]:
    return required - permissions_for(role)
