import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_tenant_context, require_roles
from app.core.config import settings
from app.core.rate_limit import limiter
from app.core.security import hash_password
from app.db.session import get_db
from app.db.tenant_session import TenantContext
from app.models.models import (
    Invitation,
    InvitationStatus,
    Membership,
    NotificationEvent,
    Organization,
    OrgRole,
    PasswordResetToken,
    RefreshSession,
    Role,
    User,
)
from app.schemas.common import TokenPair, UserOut
from app.services.audit import record_audit
from app.services.auth import authenticate, create_user, issue_tokens, rotate_refresh_token
from app.services.notifications import notify
from app.services.security_tokens import hash_token
from app.services.tenancy import ensure_membership

# The deprecated global User.role still exists on the model, so an invited member needs a
# coherent value for it until the phase 4 contract migration drops the column. This is the
# inverse of LEGACY_ROLE_TO_ORG_ROLE in services/permissions.py.
LEGACY_ORG_ROLE_TO_ROLE = {
    OrgRole.SCHOOL_ADMIN.value: Role.ADMIN.value,
    OrgRole.PRINCIPAL.value: Role.PRINCIPAL.value,
    OrgRole.HR_MANAGER.value: Role.INTERVIEWER.value,
    OrgRole.INTERVIEWER.value: Role.INTERVIEWER.value,
    OrgRole.REVIEWER.value: Role.REVIEWER.value,
}

router = APIRouter(prefix="/auth", tags=["auth"])
class LoginRequest(BaseModel): email: str = Field(min_length=3, max_length=320); password: str = Field(min_length=1, max_length=256)
class RefreshRequest(BaseModel): refresh_token: str | None = None
class UserCreate(BaseModel):
    email: EmailStr; full_name: str = Field(min_length=1,max_length=200); password: str = Field(min_length=12,max_length=256); role: str
class PasswordResetRequest(BaseModel): email: EmailStr
class PasswordResetConfirm(BaseModel): token: str; new_password: str = Field(min_length=12,max_length=256)

# Browser sessions keep the refresh token in an HttpOnly cookie scoped to the auth routes, so
# page scripts never see it; the short-lived access token lives only in frontend memory.
# The body field remains for non-browser API clients.
REFRESH_COOKIE = 'dps_refresh'
REFRESH_COOKIE_PATH = '/api/v1/auth'


def _set_refresh_cookie(response: Response, token: str):
    response.set_cookie(REFRESH_COOKIE, token, max_age=settings.refresh_token_days * 86400, httponly=True,
                        secure=settings.environment == 'production', samesite='strict', path=REFRESH_COOKIE_PATH)


@router.post('/login', response_model=TokenPair)
@limiter.limit(lambda: settings.rate_limit_login)
async def login(request: Request, body: LoginRequest, response: Response, db: AsyncSession = Depends(get_db)):
    user = await authenticate(db, body.email, body.password)
    if not user: raise HTTPException(status_code=401, detail='Invalid credentials')
    access, refresh = await issue_tokens(db, user); await record_audit(db, actor_user_id=user.id, action='auth.login', resource_type='user', resource_id=user.id, commit=True)
    _set_refresh_cookie(response, refresh)
    return TokenPair(access_token=access, refresh_token=refresh)

@router.post('/refresh', response_model=TokenPair)
@limiter.limit(lambda: settings.rate_limit_refresh)
async def refresh(request: Request, response: Response, body: RefreshRequest | None = None, db: AsyncSession = Depends(get_db), dps_refresh: str | None = Cookie(default=None)):
    raw = (body.refresh_token if body else None) or dps_refresh
    if not raw: raise HTTPException(status_code=401, detail='Invalid refresh token')
    try: access, token = await rotate_refresh_token(db, raw)
    except Exception: raise HTTPException(status_code=401, detail='Invalid refresh token') from None
    _set_refresh_cookie(response, token)
    return TokenPair(access_token=access, refresh_token=token)

@router.post('/logout')
async def logout(response: Response, body: RefreshRequest | None = None, db: AsyncSession = Depends(get_db), dps_refresh: str | None = Cookie(default=None)):
    """Revoke the presented refresh session. Works with an expired access token so sign-out always succeeds."""
    from app.core.security import decode_token
    response.delete_cookie(REFRESH_COOKIE, path=REFRESH_COOKIE_PATH)
    raw = (body.refresh_token if body else None) or dps_refresh
    try: payload = decode_token(raw or '', 'refresh')
    except Exception: return {'message':'Logged out'}
    session = await db.scalar(select(RefreshSession).where(RefreshSession.token_jti == payload.get('jti')))
    if session and str(session.user_id) == str(payload.get('sub')):
        session.revoked_at = datetime.now(UTC)
        await record_audit(db, actor_user_id=session.user_id, action='auth.logout', resource_type='user', resource_id=session.user_id)
        await db.commit()
    return {'message':'Logged out'}

@router.post('/password-reset/request')
@limiter.limit(lambda: settings.rate_limit_password_reset)
async def request_reset(request: Request, body: PasswordResetRequest, db: AsyncSession = Depends(get_db)):
    user = await db.scalar(select(User).where(User.email == body.email.lower().strip()))
    token = secrets.token_urlsafe(48)
    if user and user.is_active:
        now = datetime.now(UTC)
        await db.execute(PasswordResetToken.__table__.update().where(
            PasswordResetToken.user_id == user.id,
            PasswordResetToken.used_at.is_(None),
        ).values(used_at=now))
        raw_hash = hash_token(token)
        db.add(PasswordResetToken(user_id=user.id, token_hash=raw_hash, expires_at=now+timedelta(minutes=30)))
        await record_audit(db, actor_user_id=user.id, action='auth.password_reset_requested', resource_type='user', resource_id=user.id)
        await db.commit()
        result={'message':'If the account exists, a password reset has been issued.'}
        if settings.expose_demo_reset_token and settings.environment != 'production': result['demo_token']=token
        return result
    await db.commit(); return {'message':'If the account exists, a password reset has been issued.'}

@router.post('/password-reset/confirm')
async def confirm_reset(body: PasswordResetConfirm, db: AsyncSession = Depends(get_db)):
    token_hash = hash_token(body.token)
    row = await db.scalar(select(PasswordResetToken).where(PasswordResetToken.token_hash == token_hash))
    now = datetime.now(UTC)
    if not row or row.used_at or row.expires_at <= now: raise HTTPException(status_code=400, detail='Invalid or expired reset token')
    user = await db.get(User, row.user_id)
    if not user or not user.is_active: raise HTTPException(status_code=400, detail='Invalid or expired reset token')
    user.password_hash = hash_password(body.new_password); row.used_at = now
    await db.execute(RefreshSession.__table__.update().where(RefreshSession.user_id == user.id, RefreshSession.revoked_at.is_(None)).values(revoked_at=now))
    await record_audit(db, actor_user_id=user.id, action='auth.password_reset_completed', resource_type='user', resource_id=user.id)
    # ACCOUNT_SECURITY ignores notification preferences by design: someone who has muted
    # notifications has not agreed to be kept unaware that their password changed, and an
    # attacker holding a session must not be able to silence the warning about it. Every
    # other session was just revoked above, so the owner will see this on their next
    # sign-in even if they are not looking now.
    await notify(
        db,
        user_id=user.id,
        event=NotificationEvent.ACCOUNT_SECURITY.value,
        title="Your password was changed",
        body=(
            "Your password was reset and all other sessions were signed out. "
            "If this was not you, contact your administrator immediately."
        ),
        resource_type="user",
        resource_id=user.id,
        dedupe_key=f"account.security:password_reset:{row.id}",
    )
    await db.commit(); return {'message':'Password reset completed'}

@router.get('/me', response_model=UserOut)
async def me(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    # Resolved from Membership rather than from the legacy User.role column, because a
    # super administrator is not a school role and has no representation there at all --
    # a client reading `role` alone cannot tell an operator from an ordinary admin.
    membership = await db.scalar(
        select(Membership).where(Membership.user_id == user.id, Membership.is_active.is_(True))
    )
    return UserOut.model_validate(
        {**user.__dict__, "organization_role": membership.role if membership else None}
    )

@router.post('/users', response_model=UserOut)
async def create_staff(body: UserCreate, db: AsyncSession = Depends(get_db), admin: User = Depends(require_roles(Role.ADMIN.value)), context: TenantContext = Depends(get_tenant_context)):
    try: user = await create_user(db, body.email, body.full_name, body.password, body.role)
    except ValueError as exc: raise HTTPException(status_code=400, detail=str(exc)) from exc
    await db.flush()
    # Staff created by an administrator join THAT administrator's organization. Without a
    # membership the new account authenticates but cannot reach a single tenant-scoped
    # endpoint, so the account would look created and be unusable.
    organization = await db.get(Organization, context.tenant_id)
    if organization is None: raise HTTPException(status_code=409, detail='Your organization no longer exists')
    membership = await ensure_membership(db, user, organization)
    await record_audit(db, actor_user_id=admin.id, action='user.created', resource_type='user', resource_id=user.id, metadata={'organization_id': str(organization.id), 'membership_role': membership.role})
    await db.commit(); await db.refresh(user); return user


class AdminPasswordReset(BaseModel):
    new_password: str = Field(min_length=12, max_length=256)


@router.post('/users/{user_id}/reset-password')
async def admin_reset_password(
    user_id: UUID,
    body: AdminPasswordReset,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_roles(Role.ADMIN.value)),
    context: TenantContext = Depends(get_tenant_context),
):
    """Set a new password for a member of staff who cannot sign in.

    Without this a forgotten password was unrecoverable: no mail server is configured, so
    the self-service reset issues a token that reaches nobody, and there was no other way
    back in. In a school of twenty teachers that is a question of weeks.

    Three constraints make it safe enough to hand to a school administrator.

    SAME ORGANIZATION ONLY. The target must hold an active membership of the caller's
    tenant. Otherwise an administrator at one school could reset an account at another,
    which is the whole multi-tenant boundary gone in one request.

    NO UPWARD RESET. An administrator may not reset a SUPER_ADMIN. A school administrator
    who could would simply take the platform: set the password, sign in, and hold every
    permission there is. This is the quiet escalation path that an endpoint like this
    exists to create, so it is closed explicitly rather than left to role arithmetic.

    EVERY SESSION REVOKED, AND THE OWNER TOLD. The account's refresh tokens are revoked,
    so a session open on a lost phone stops working, and an ACCOUNT_SECURITY notification
    goes to the owner -- which they see at their next sign-in whatever their notification
    preferences say. That notification is the check on this endpoint: an administrator who
    resets an account in order to use it cannot do so unnoticed, and the audit record
    names them.

    The administrator necessarily knows the new password, so this is a temporary
    credential to be handed over and changed, not a way to set someone's lasting one. The
    proper follow-up is to force a change at next sign-in; until that exists, the
    notification and the audit entry are what make the action visible.
    """
    target = await db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail='User not found')

    membership = await db.scalar(
        select(Membership).where(
            Membership.user_id == target.id,
            Membership.organization_id == context.tenant_id,
            Membership.is_active.is_(True),
        )
    )
    if membership is None:
        # Deliberately the same answer as a missing user: whether an account exists at
        # another school is not this administrator's to learn.
        raise HTTPException(status_code=404, detail='User not found')

    if membership.role == OrgRole.SUPER_ADMIN.value:
        raise HTTPException(
            status_code=403,
            detail='A platform administrator account cannot be reset from here',
        )

    target.password_hash = hash_password(body.new_password)
    # Same revocation the self-service reset performs: a session open on a lost or
    # handed-on device must not survive the password that protected it.
    await db.execute(
        RefreshSession.__table__.update()
        .where(RefreshSession.user_id == target.id, RefreshSession.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC))
    )
    await notify(
        db,
        user_id=target.id,
        event=NotificationEvent.ACCOUNT_SECURITY.value,
        title='Your password was reset by an administrator',
        body=(
            f'{admin.full_name} set a new password for your account and signed out your '
            'other sessions. Please change it after signing in. If you did not ask for '
            'this, report it immediately.'
        ),
        tenant_id=context.tenant_id,
        resource_type='user',
        resource_id=target.id,
    )
    await record_audit(
        db,
        actor_user_id=admin.id,
        action='user.password_reset_by_admin',
        resource_type='user',
        resource_id=target.id,
        metadata={'organization_id': str(context.tenant_id), 'target_role': membership.role},
    )
    await db.commit()
    # The password is never echoed: the administrator already has it, and a response body
    # is logged and cached in places a password should not reach.
    return {'message': 'Password reset. Tell the user to sign in and change it.'}


class InvitationAccept(BaseModel):
    token: str = Field(min_length=10, max_length=256)
    full_name: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=12, max_length=256)


@router.post('/invitations/accept', status_code=201)
@limiter.limit(lambda: settings.rate_limit_login)
async def accept_invitation(request: Request, body: InvitationAccept, db: AsyncSession = Depends(get_db)):
    """Join an organization with an invitation token.

    Unauthenticated by design: the token IS the proof, which is why only its hash is
    stored and why this route is rate limited like a credential endpoint.

    Every failure returns the same message. Distinguishing "no such token" from "expired"
    or "already used" would let a holder of one token probe for others.
    """
    invalid = HTTPException(status_code=400, detail='This invitation link is not valid or has expired')

    invitation = await db.scalar(select(Invitation).where(Invitation.token_hash == hash_token(body.token)))
    if invitation is None or invitation.status != InvitationStatus.PENDING.value:
        raise invalid

    expires_at = invitation.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    if expires_at < datetime.now(UTC):
        invitation.status = InvitationStatus.EXPIRED.value
        await db.commit()
        raise invalid

    organization = await db.get(Organization, invitation.organization_id)
    if organization is None or organization.status == 'suspended':
        raise invalid

    user = await db.scalar(select(User).where(User.email == invitation.email))
    if user is None:
        # The invited email is authoritative; a different address in the body would let a
        # token be redeemed for an account its sender never approved.
        user = User(
            email=invitation.email,
            full_name=body.full_name,
            password_hash=hash_password(body.password),
            role=LEGACY_ORG_ROLE_TO_ROLE.get(invitation.role, Role.INTERVIEWER.value),
        )
        db.add(user)
        await db.flush()

    existing = await db.scalar(select(Membership).where(
        Membership.user_id == user.id,
        Membership.organization_id == invitation.organization_id,
    ))
    if existing is None:
        db.add(Membership(
            user_id=user.id,
            organization_id=invitation.organization_id,
            role=invitation.role,
            branch_id=invitation.branch_id,
            is_active=True,
            invited_by=invitation.invited_by,
        ))

    invitation.status = InvitationStatus.ACCEPTED.value
    invitation.accepted_at = datetime.now(UTC)

    await record_audit(
        db,
        actor_user_id=user.id,
        action='invitation.accepted',
        resource_type='invitation',
        resource_id=invitation.id,
        metadata={'organization_id': str(invitation.organization_id), 'role': invitation.role},
    )
    await db.commit()
    return {'email': user.email, 'organization_id': str(invitation.organization_id), 'role': invitation.role}
