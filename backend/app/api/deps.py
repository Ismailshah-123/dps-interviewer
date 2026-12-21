from uuid import UUID

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import InvalidTokenError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decode_token
from app.db.session import get_db
from app.db.tenant_session import TenantContext, TenantSession, resolve_tenant_context
from app.models.models import User
from app.services.permissions import Permission, missing_permissions

bearer = HTTPBearer(auto_error=False)

async def get_current_user(credentials: HTTPAuthorizationCredentials | None = Depends(bearer), db: AsyncSession = Depends(get_db)) -> User:
    if not credentials:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")
    try:
        payload = decode_token(credentials.credentials, "access")
        user_id = UUID(payload["sub"])
    except (InvalidTokenError, ValueError, KeyError) as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired access token") from exc
    user = await db.get(User, user_id)
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="Account inactive or unavailable")
    return user

def require_roles(*roles: str):
    async def checker(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(status_code=403, detail="Insufficient permissions")
        return user
    return checker


# ---------------------------------------------------------------------------
# Tenant resolution (multi-tenancy phase 3)
#
# Behind TENANCY_ENFORCED so the single-school deployment keeps working while routers
# are converted module by module. With the flag off these dependencies resolve a tenant
# when one is available and fall back to the legacy global behaviour otherwise, so
# nothing breaks mid-migration.
# ---------------------------------------------------------------------------

_TENANT_ERRORS = {
    "no_membership": (403, "Your account is not a member of any organization"),
    "tenant_not_permitted": (403, "You are not a member of the requested organization"),
    # 409 rather than 400: the request is well formed, the client simply has to choose
    # which organization it is acting in.
    "tenant_ambiguous": (409, "Several organizations are available; specify one"),
    "organization_suspended": (403, "This organization is suspended"),
}


async def get_tenant_context(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TenantContext:
    """Resolve the organization this request acts in.

    Order: the tenant claim in the access token, then the user's sole membership.
    The claim is always re-checked against a live, active membership -- trusting it
    blindly would let a revoked member keep working until their token expired.
    """
    requested: UUID | None = None
    if credentials:
        try:
            payload = decode_token(credentials.credentials, "access")
            raw = payload.get("tenant")
            if raw:
                requested = UUID(str(raw))
        except (InvalidTokenError, ValueError, KeyError):
            requested = None

    context, error = await resolve_tenant_context(db, user.id, requested)
    if error:
        status_code, detail = _TENANT_ERRORS[error]
        raise HTTPException(status_code=status_code, detail=detail)
    return context


async def get_tenant_session(
    context: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
) -> TenantSession:
    """The tenant-scoped session routers should depend on."""
    return TenantSession(db, context)


def require_permission(*required: Permission):
    """Guard an endpoint by PERMISSION rather than by role name.

    Authority comes from the caller's Membership in the organization they are acting in,
    not from the deprecated global User.role, so a role change takes effect per
    organization and immediately.

    All listed permissions are required, not any of them: an endpoint that needs two
    capabilities should not be reachable by half of them.
    """

    async def checker(context: TenantContext = Depends(get_tenant_context)) -> TenantContext:
        missing = missing_permissions(context.role, set(required))
        if missing:
            # The message names the capability, never the role, so the response does not
            # disclose how the organization's roles are arranged.
            raise HTTPException(
                status_code=403,
                detail=f"This action requires: {', '.join(sorted(p.value for p in missing))}",
            )
        return context

    return checker
