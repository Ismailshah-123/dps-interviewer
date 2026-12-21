"""Organization, branch and invitation management.

Covers the spec section 31 acceptance criteria "School onboarding works", "Staff
invitation works" and "Role assignment works", which until now had no API at all: an
organization could only be created by a migration or by the first-boot seed.

Authorization is by PERMISSION throughout (services/permissions.py), never by role name,
and every tenant-owned read is scoped by the TenantSession. Platform-level routes require
PLATFORM_ORGANIZATIONS, which only a super admin holds.
"""

import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, get_tenant_context, require_permission
from app.core.security import hash_password
from app.db.tenant_session import TenantContext
from app.models.models import (
    Branch,
    Invitation,
    InvitationStatus,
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
from app.services.audit import record_audit
from app.services.permissions import Permission
from app.services.security_tokens import hash_token

router = APIRouter(prefix="/organizations", tags=["organizations"])

INVITATION_TTL_DAYS = 7


class OrganizationCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    slug: str = Field(min_length=2, max_length=100, pattern=r"^[a-z0-9][a-z0-9-]*$")
    school_name: str | None = Field(default=None, max_length=200)
    branch_name: str = Field(default="Main", max_length=200)
    admin_email: EmailStr
    admin_full_name: str = Field(min_length=1, max_length=200)
    admin_password: str = Field(min_length=12, max_length=256)


class OrganizationUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    primary_color: str | None = Field(default=None, max_length=32)
    secondary_color: str | None = Field(default=None, max_length=32)
    contact_email: EmailStr | None = None
    contact_phone: str | None = Field(default=None, max_length=64)
    recording_retention_days: int | None = Field(default=None, ge=1, le=3650)
    report_retention_days: int | None = Field(default=None, ge=1, le=3650)


class BranchCreate(BaseModel):
    school_id: UUID
    name: str = Field(min_length=1, max_length=200)
    address: str | None = None


class InvitationCreate(BaseModel):
    email: EmailStr
    role: str
    branch_id: UUID | None = None


class InvitationAccept(BaseModel):
    token: str = Field(min_length=10, max_length=256)
    full_name: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=12, max_length=256)


def _organization_out(organization: Organization) -> dict:
    return {
        "id": str(organization.id),
        "name": organization.name,
        "slug": organization.slug,
        "status": organization.status,
        "primary_color": organization.primary_color,
        "secondary_color": organization.secondary_color,
        "contact_email": organization.contact_email,
        "contact_phone": organization.contact_phone,
        "recording_retention_days": organization.recording_retention_days,
        "report_retention_days": organization.report_retention_days,
        "logo_storage_key": organization.logo_storage_key,
    }


# --- platform-level onboarding -------------------------------------------------------


@router.post("", status_code=201)
async def create_organization(
    body: OrganizationCreate,
    db: AsyncSession = Depends(get_db),
    actor: User = Depends(get_current_user),
    context: TenantContext = Depends(require_permission(Permission.PLATFORM_ORGANIZATIONS)),
):
    """Onboard a school: organization, school, branch, subscription and first administrator.

    Created as one unit rather than in steps, because an organization without an
    administrator cannot be administered and would need a second privileged call to become
    usable -- a half-created tenant is worse than none.
    """
    slug = body.slug.lower()
    if await db.scalar(select(Organization).where(Organization.slug == slug)):
        raise HTTPException(status_code=409, detail="That organization slug is already taken")

    email = body.admin_email.lower().strip()
    if await db.scalar(select(User).where(User.email == email)):
        raise HTTPException(status_code=409, detail="That administrator email already exists")

    organization = Organization(name=body.name, slug=slug, status=OrganizationStatus.TRIAL.value)
    db.add(organization)
    await db.flush()

    school = School(
        organization_id=organization.id,
        name=body.school_name or body.name,
        is_active=True,
    )
    db.add(school)
    await db.flush()

    branch = Branch(
        school_id=school.id,
        organization_id=organization.id,
        name=body.branch_name,
        is_active=True,
    )
    db.add(branch)

    db.add(Subscription(
        organization_id=organization.id,
        plan="trial",
        status=SubscriptionStatus.TRIALING.value,
        trial_ends_at=datetime.now(UTC) + timedelta(days=30),
    ))

    admin = User(
        email=email,
        full_name=body.admin_full_name,
        password_hash=hash_password(body.admin_password),
        role=Role.ADMIN.value,
    )
    db.add(admin)
    await db.flush()

    db.add(Membership(
        user_id=admin.id,
        organization_id=organization.id,
        role=OrgRole.SCHOOL_ADMIN.value,
        is_active=True,
        invited_by=actor.id,
    ))

    await record_audit(
        db,
        actor_user_id=actor.id,
        action="organization.created",
        resource_type="organization",
        resource_id=organization.id,
        metadata={"slug": slug, "admin_email": email},
    )
    await db.commit()
    await db.refresh(organization)

    assert context is not None
    return _organization_out(organization) | {"school_id": str(school.id)}


@router.get("")
async def list_organizations(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    _: TenantContext = Depends(require_permission(Permission.PLATFORM_ORGANIZATIONS)),
):
    """Every organization on the platform. Super admin only."""
    total = int(await db.scalar(select(func.count()).select_from(Organization)) or 0)
    rows = (await db.scalars(
        select(Organization).order_by(Organization.created_at.desc()).offset(skip).limit(limit)
    )).all()
    return {
        "items": [_organization_out(o) for o in rows],
        "meta": {"total": total, "skip": skip, "limit": limit,
                 "has_more": skip + len(rows) < total},
    }


# --- the caller's own organization -----------------------------------------------------


@router.get("/me")
async def my_organization(
    db: AsyncSession = Depends(get_db),
    context: TenantContext = Depends(get_tenant_context),
):
    """The organization the caller is acting in, with its schools and branches.

    Readable by any member: the UI needs the name, branding and branch list to render,
    and none of it is confidential within the organization.
    """
    organization = await db.get(Organization, context.tenant_id)
    if organization is None:
        raise HTTPException(status_code=404, detail="Organization not found")

    schools = (await db.scalars(
        select(School).where(School.organization_id == organization.id).order_by(School.name)
    )).all()
    branches = (await db.scalars(
        select(Branch).where(Branch.organization_id == organization.id).order_by(Branch.name)
    )).all()

    return _organization_out(organization) | {
        "schools": [{"id": str(s.id), "name": s.name, "is_active": s.is_active} for s in schools],
        "branches": [
            {"id": str(b.id), "school_id": str(b.school_id), "name": b.name,
             "address": b.address, "is_active": b.is_active}
            for b in branches
        ],
        "role": context.role,
        "branch_scope": str(context.branch_id) if context.branch_id else None,
    }


@router.patch("/me")
async def update_my_organization(
    body: OrganizationUpdate,
    db: AsyncSession = Depends(get_db),
    actor: User = Depends(get_current_user),
    context: TenantContext = Depends(require_permission(Permission.ORGANIZATION_SETTINGS)),
):
    """Update settings, branding and retention for the caller's own organization.

    The tenant comes from the caller's membership, never from the request body, so this
    endpoint cannot be pointed at another organization.
    """
    organization = await db.get(Organization, context.tenant_id)
    if organization is None:
        raise HTTPException(status_code=404, detail="Organization not found")

    values = body.model_dump(exclude_unset=True)
    for field, value in values.items():
        setattr(organization, field, value)

    await record_audit(
        db,
        actor_user_id=actor.id,
        action="organization.updated",
        resource_type="organization",
        resource_id=organization.id,
        metadata={"fields": sorted(values)},
    )
    await db.commit()
    await db.refresh(organization)
    return _organization_out(organization)


@router.post("/me/branches", status_code=201)
async def create_branch(
    body: BranchCreate,
    db: AsyncSession = Depends(get_db),
    actor: User = Depends(get_current_user),
    context: TenantContext = Depends(require_permission(Permission.BRANCH_MANAGE)),
):
    school = await db.get(School, body.school_id)
    # Checked against the caller's own tenant, so a school id from another organization
    # reads as absent rather than forbidden.
    if school is None or school.organization_id != context.tenant_id:
        raise HTTPException(status_code=404, detail="School not found")

    existing = await db.scalar(
        select(Branch).where(Branch.school_id == school.id, Branch.name == body.name)
    )
    if existing:
        raise HTTPException(status_code=409, detail="A branch with that name already exists")

    branch = Branch(
        school_id=school.id,
        organization_id=context.tenant_id,
        name=body.name,
        address=body.address,
        is_active=True,
    )
    db.add(branch)
    await db.flush()

    await record_audit(
        db,
        actor_user_id=actor.id,
        action="branch.created",
        resource_type="branch",
        resource_id=branch.id,
        metadata={"school_id": str(school.id), "name": branch.name},
    )
    await db.commit()
    return {"id": str(branch.id), "school_id": str(school.id), "name": branch.name}


# --- staff invitations --------------------------------------------------------------


@router.post("/me/invitations", status_code=201)
async def invite_staff(
    body: InvitationCreate,
    db: AsyncSession = Depends(get_db),
    actor: User = Depends(get_current_user),
    context: TenantContext = Depends(require_permission(Permission.STAFF_INVITE)),
):
    """Invite someone to join this organization in a given role.

    Only the token HASH is stored. A readable invitation token in the database is a
    standing account takeover for anyone who can read the table, including a backup.
    The plaintext is returned ONCE, to be delivered out of band.
    """
    if body.role not in {r.value for r in OrgRole}:
        raise HTTPException(status_code=400, detail="Invalid role")
    # Platform authority is not an organization's to hand out.
    if body.role == OrgRole.SUPER_ADMIN.value:
        raise HTTPException(status_code=403, detail="Platform roles cannot be granted by an organization")

    email = body.email.lower().strip()

    if body.branch_id is not None:
        branch = await db.get(Branch, body.branch_id)
        if branch is None or branch.organization_id != context.tenant_id:
            raise HTTPException(status_code=404, detail="Branch not found")

    existing_user = await db.scalar(select(User).where(User.email == email))
    if existing_user is not None:
        already = await db.scalar(select(Membership).where(
            Membership.user_id == existing_user.id,
            Membership.organization_id == context.tenant_id,
        ))
        if already is not None:
            raise HTTPException(status_code=409, detail="That person is already a member")

    pending = await db.scalar(select(Invitation).where(
        Invitation.organization_id == context.tenant_id,
        Invitation.email == email,
        Invitation.status == InvitationStatus.PENDING.value,
    ))
    if pending is not None:
        raise HTTPException(status_code=409, detail="An invitation is already pending for that email")

    token = secrets.token_urlsafe(48)
    invitation = Invitation(
        organization_id=context.tenant_id,
        email=email,
        role=body.role,
        branch_id=body.branch_id,
        token_hash=hash_token(token),
        status=InvitationStatus.PENDING.value,
        invited_by=actor.id,
        expires_at=datetime.now(UTC) + timedelta(days=INVITATION_TTL_DAYS),
    )
    db.add(invitation)
    await db.flush()

    await record_audit(
        db,
        actor_user_id=actor.id,
        action="invitation.created",
        resource_type="invitation",
        resource_id=invitation.id,
        metadata={"email": email, "role": body.role},
    )
    await db.commit()

    return {
        "id": str(invitation.id),
        "email": email,
        "role": body.role,
        "expires_at": invitation.expires_at,
        # Shown once. There is no endpoint that can retrieve it again.
        "token": token,
    }


@router.get("/me/invitations")
async def list_invitations(
    db: AsyncSession = Depends(get_db),
    context: TenantContext = Depends(require_permission(Permission.STAFF_VIEW)),
):
    rows = (await db.scalars(
        select(Invitation)
        .where(Invitation.organization_id == context.tenant_id)
        .order_by(Invitation.created_at.desc())
    )).all()
    return {
        "items": [
            {
                "id": str(i.id),
                "email": i.email,
                "role": i.role,
                "status": i.status,
                "expires_at": i.expires_at,
                "accepted_at": i.accepted_at,
            }
            for i in rows
        ]
    }


@router.post("/me/invitations/{invitation_id}/revoke")
async def revoke_invitation(
    invitation_id: UUID,
    db: AsyncSession = Depends(get_db),
    actor: User = Depends(get_current_user),
    context: TenantContext = Depends(require_permission(Permission.STAFF_MANAGE)),
):
    invitation = await db.get(Invitation, invitation_id)
    if invitation is None or invitation.organization_id != context.tenant_id:
        raise HTTPException(status_code=404, detail="Invitation not found")
    if invitation.status != InvitationStatus.PENDING.value:
        raise HTTPException(status_code=409, detail=f"Invitation is already {invitation.status}")

    invitation.status = InvitationStatus.REVOKED.value
    invitation.revoked_at = datetime.now(UTC)
    await record_audit(
        db,
        actor_user_id=actor.id,
        action="invitation.revoked",
        resource_type="invitation",
        resource_id=invitation.id,
        metadata={"email": invitation.email},
    )
    await db.commit()
    return {"id": str(invitation.id), "status": invitation.status}
