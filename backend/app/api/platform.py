"""Platform operator view (spec sections 4 and 21).

Every other router in this application is scoped to ONE organization. This one is
deliberately not: it answers questions a SaaS operator has to be able to answer -- how
many schools are on the platform, which are active, where the load is.

That makes it the one place where a scoping mistake leaks across every tenant at once
rather than between two, so three rules hold here and are tested:

  1. Access requires Permission.PLATFORM_*, which only OrgRole.SUPER_ADMIN holds. A school
     administrator with every school-level permission still gets 403.
  2. Nothing here returns candidate, interview, transcript or summary CONTENT. Counts and
     status only. An operator needs to know a school has 40 interviews this month; they
     have no business reading them, and a platform dashboard is the obvious place for that
     line to be crossed quietly.
  3. Queries use the unscoped session EXPLICITLY, so a reader can see that crossing tenant
     boundaries was intended here rather than forgotten.
"""

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_permission
from app.db.tenant_session import TenantContext
from app.models.models import (
    Interview,
    InterviewStatus,
    Membership,
    Organization,
    OrganizationStatus,
    User,
)
from app.services.permissions import Permission

router = APIRouter(prefix="/platform", tags=["platform"])


@router.get("/stats")
async def platform_stats(
    db: AsyncSession = Depends(get_db),
    _: TenantContext = Depends(require_permission(Permission.PLATFORM_ORGANIZATIONS)),
):
    """Counts across every organization. No tenant content, ever."""
    now = datetime.now(UTC)
    last_30 = now - timedelta(days=30)

    organizations = int(await db.scalar(select(func.count()).select_from(Organization)) or 0)
    active_organizations = int(
        await db.scalar(
            select(func.count()).select_from(Organization).where(Organization.status == OrganizationStatus.ACTIVE.value)
        )
        or 0
    )
    users = int(await db.scalar(select(func.count()).select_from(User)) or 0)
    active_users = int(
        await db.scalar(select(func.count()).select_from(User).where(User.is_active.is_(True))) or 0
    )
    interviews = int(await db.scalar(select(func.count()).select_from(Interview)) or 0)
    interviews_30d = int(
        await db.scalar(
            select(func.count()).select_from(Interview).where(Interview.created_at >= last_30)
        )
        or 0
    )

    # Status mix tells an operator whether work is flowing or piling up in review.
    status_rows = (
        await db.execute(
            select(Interview.status, func.count()).group_by(Interview.status)
        )
    ).all()

    # Per-organization activity. Name and counts only -- deliberately nothing else.
    per_org_rows = (
        await db.execute(
            select(
                Organization.id,
                Organization.name,
                Organization.status,
                func.count(Interview.id),
            )
            .outerjoin(Interview, Interview.tenant_id == Organization.id)
            .group_by(Organization.id, Organization.name, Organization.status)
            .order_by(func.count(Interview.id).desc())
            .limit(50)
        )
    ).all()

    return {
        "organizations": {"total": organizations, "active": active_organizations},
        "users": {"total": users, "active": active_users},
        "interviews": {
            "total": interviews,
            "last_30_days": interviews_30d,
            "awaiting_review": sum(
                count
                for status, count in status_rows
                if status
                in {
                    InterviewStatus.NEEDS_REVIEW.value,
                    InterviewStatus.SUBMITTED.value,
                    InterviewStatus.PRINCIPAL_REVIEW.value,
                }
            ),
            "failed": sum(
                count for status, count in status_rows if status == InterviewStatus.FAILED.value
            ),
            "by_status": {status: count for status, count in status_rows},
        },
        "schools": [
            {
                "id": str(org_id),
                "name": name,
                "status": status,
                "interviews": int(count),
            }
            for org_id, name, status, count in per_org_rows
        ],
        "generated_at": now,
    }


@router.get("/organizations")
async def platform_organizations(
    db: AsyncSession = Depends(get_db),
    _: TenantContext = Depends(require_permission(Permission.PLATFORM_ORGANIZATIONS)),
):
    """Every organization with its staff count, for the operator's school list."""
    rows = (
        await db.execute(
            select(
                Organization.id,
                Organization.name,
                Organization.status,
                Organization.created_at,
                func.count(Membership.id),
            )
            .outerjoin(
                Membership,
                (Membership.organization_id == Organization.id) & Membership.is_active.is_(True),
            )
            .group_by(
                Organization.id, Organization.name, Organization.status, Organization.created_at
            )
            .order_by(Organization.created_at.desc())
        )
    ).all()
    return {
        "items": [
            {
                "id": str(org_id),
                "name": name,
                "status": status,
                "created_at": created_at,
                "staff": int(staff),
            }
            for org_id, name, status, created_at, staff in rows
        ]
    }
