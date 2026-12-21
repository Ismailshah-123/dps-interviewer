"""Default-organization bootstrap.

A fresh deployment has no organizations, so the seeded administrator would have no
Membership and every tenant-scoped endpoint would answer "not a member of any
organization". This creates the same default organization, school, branch and
subscription that the phase 2 backfill migration creates, so a fresh install and a
migrated install end up in the same shape.

Kept separate from the migration on purpose: a migration must stay stable against future
code changes, so it does not import application services. The two are held in step by
test_default_organization_matches_migration.
"""

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.models import (
    Branch,
    Membership,
    Organization,
    OrganizationStatus,
    OrgRole,
    Role,
    School,
    Subscription,
    SubscriptionStatus,
    User,
)

logger = logging.getLogger(__name__)

# The deprecated global User.role mapped onto OrgRole. Mirrors ROLE_MAP in migration
# c1d2e3f40002. "administrator" becomes school_admin rather than super_admin: super_admin
# is platform-level authority over every organization.
LEGACY_ROLE_MAP = {
    Role.ADMIN.value: OrgRole.SCHOOL_ADMIN.value,
    Role.PRINCIPAL.value: OrgRole.PRINCIPAL.value,
    Role.INTERVIEWER.value: OrgRole.INTERVIEWER.value,
    Role.REVIEWER.value: OrgRole.REVIEWER.value,
}
FALLBACK_ROLE = OrgRole.INTERVIEWER.value


async def ensure_default_organization(db: AsyncSession) -> Organization:
    """Create the default organization hierarchy if it does not exist. Idempotent."""
    organization = await db.scalar(
        select(Organization).where(Organization.slug == settings.default_organization_slug)
    )
    if organization is None:
        organization = Organization(
            name=settings.default_organization_name,
            slug=settings.default_organization_slug,
            status=OrganizationStatus.ACTIVE.value,
        )
        db.add(organization)
        await db.flush()
        logger.info(
            "default_organization_created",
            extra={"event": "tenancy.organization_created", "slug": organization.slug},
        )

    school = await db.scalar(
        select(School).where(
            School.organization_id == organization.id,
            School.name == settings.default_school_name,
        )
    )
    if school is None:
        school = School(
            organization_id=organization.id, name=settings.default_school_name, is_active=True
        )
        db.add(school)
        await db.flush()

    branch = await db.scalar(
        select(Branch).where(
            Branch.school_id == school.id, Branch.name == settings.default_branch_name
        )
    )
    if branch is None:
        branch = Branch(
            school_id=school.id,
            organization_id=organization.id,
            name=settings.default_branch_name,
            is_active=True,
        )
        db.add(branch)
        await db.flush()

    subscription = await db.scalar(
        select(Subscription).where(Subscription.organization_id == organization.id)
    )
    if subscription is None:
        db.add(Subscription(
            organization_id=organization.id,
            plan="institution",
            status=SubscriptionStatus.ACTIVE.value,
        ))

    return organization


async def ensure_membership(db: AsyncSession, user: User, organization: Organization) -> Membership:
    """Give a user a Membership in this organization, derived from their legacy role.

    Idempotent, and never widens an existing grant: a membership that is already there is
    returned untouched, so a deliberate role change is not reverted on the next boot.
    """
    membership = await db.scalar(
        select(Membership).where(
            Membership.user_id == user.id,
            Membership.organization_id == organization.id,
        )
    )
    if membership is not None:
        return membership

    membership = Membership(
        user_id=user.id,
        organization_id=organization.id,
        role=LEGACY_ROLE_MAP.get(user.role, FALLBACK_ROLE),
        is_active=True,
    )
    db.add(membership)
    await db.flush()
    logger.info(
        "membership_created",
        extra={
            "event": "tenancy.membership_created",
            "organization": organization.slug,
            "role": membership.role,
        },
    )
    return membership
