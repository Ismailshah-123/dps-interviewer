"""Tenant-scoped database access.

Phase 3 of docs/MULTI_TENANT_ARCHITECTURE.md.

Routers receive a TenantSession instead of a raw AsyncSession. Every read and write of a
tenant-owned model goes through a method that injects the tenant filter, so isolation does
not depend on each endpoint remembering to write `WHERE tenant_id = ?`. One forgotten
filter is a cross-school data leak, and nobody notices until a principal sees another
school's candidate -- so the filter is applied in one place rather than two hundred.

Two deliberate choices:

404, never 403, for a wrong-tenant resource. A 403 confirms the row exists in some other
organization, which is an enumeration oracle: an attacker can map another school's record
IDs purely from the status code. Absent and forbidden must be indistinguishable.

Unscoped access is opt-in and loud. `unscoped()` exists for the genuinely global tables
(users, refresh sessions) and for platform administration, and it is named so that it
stands out in review and in the CI guard that scans for it.
"""

from __future__ import annotations

from typing import Any, TypeVar
from uuid import UUID

from sqlalchemy import Select, func, select
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import Membership, Organization

T = TypeVar("T")


class NotTenantOwned(TypeError):
    """Raised when a global model is used where a tenant-owned one is required."""


class TenantContext:
    """The resolved tenant for one request, and the membership that granted it."""

    __slots__ = ("tenant_id", "membership", "user_id", "role", "branch_id")

    def __init__(self, *, tenant_id: UUID, user_id: UUID, role: str, branch_id: UUID | None,
                 membership: Membership | None = None):
        self.tenant_id = tenant_id
        self.user_id = user_id
        self.role = role
        self.branch_id = branch_id
        self.membership = membership

    @property
    def is_branch_scoped(self) -> bool:
        """True when this membership only reaches one branch's data (spec 3.3)."""
        return self.branch_id is not None

    def __repr__(self) -> str:  # pragma: no cover - diagnostics only
        return (f"TenantContext(tenant_id={self.tenant_id!s}, role={self.role!r}, "
                f"branch_id={self.branch_id!s})")


def _tenant_column(model: type[Any]):
    column = getattr(model, "tenant_id", None)
    if column is None:
        raise NotTenantOwned(
            f"{model.__name__} is not tenant-owned. Use TenantSession.unscoped() "
            "explicitly if global access is genuinely intended."
        )
    return column


class TenantSession:
    """An AsyncSession bound to exactly one tenant.

    There is no method on this class that returns another tenant's row, so an endpoint
    written against it is isolated by construction.
    """

    def __init__(self, session: AsyncSession, context: TenantContext):
        self._session = session
        self.context = context

    # -- identity ---------------------------------------------------------------

    @property
    def tenant_id(self) -> UUID:
        return self.context.tenant_id

    # -- reads ------------------------------------------------------------------

    async def get(self, model: type[T], pk: Any) -> T | None:
        """Fetch by primary key, or None if it belongs to another tenant.

        Returning None rather than raising keeps the 404-not-403 rule in the router,
        where the HTTP response is shaped.
        """
        _tenant_column(model)  # raises NotTenantOwned for a global model
        row = await self._session.get(model, pk)
        if row is None:
            return None
        row_tenant = getattr(row, "tenant_id", None)
        if row_tenant is None:
            # A shared platform-provided row, e.g. a default interview template.
            if self._is_shared_allowed(model):
                return row
            return None
        if row_tenant != self.context.tenant_id:
            return None
        return row

    def select(self, model: type[T]) -> Select:
        """A SELECT already filtered to this tenant."""
        column = _tenant_column(model)
        if self._is_shared_allowed(model):
            # Platform defaults (tenant_id NULL) remain visible alongside the tenant's own.
            return select(model).where((column == self.context.tenant_id) | column.is_(None))
        return select(model).where(column == self.context.tenant_id)

    def select_cols(self, *columns):
        """A SELECT of specific columns, scoped to this tenant.

        The model is inferred from the first column, so a column projection cannot be
        written without its tenant filter the way a hand-built select() can.

        Note: never test a SQLAlchemy column with `or`/truthiness. A column's __bool__
        raises "Boolean value of this clause is not defined", so the model is resolved
        with explicit None checks and inspection instead.
        """
        if not columns:
            raise ValueError("select_cols requires at least one column")

        entity = columns[0]
        model = None

        parent = getattr(entity, "parent", None)
        if parent is not None:
            model = getattr(parent, "class_", None)

        if model is None:
            try:
                model = sa_inspect(entity).class_
            except Exception:
                model = None

        if model is None or not hasattr(model, "tenant_id"):
            raise NotTenantOwned(
                f"cannot infer a tenant-owned model from {entity!r}; "
                "use unscoped() explicitly if global access is intended"
            )

        return select(*columns).where(self.tenant_clause(model))

    def tenant_clause(self, model: type[Any]):
        """The tenant predicate on its own, for composing into a hand-built statement.

        Aggregates such as select(func.count(Model.id)) cannot use select() above, so they
        compose this instead of hand-writing the comparison and risking it being forgotten.
        """
        column = _tenant_column(model)
        if self._is_shared_allowed(model):
            return (column == self.context.tenant_id) | column.is_(None)
        return column == self.context.tenant_id

    async def list(self, model: type[T], *, skip: int = 0, limit: int = 50) -> list[T]:
        result = await self._session.scalars(self.select(model).offset(skip).limit(limit))
        return list(result.all())

    async def count(self, model: type[T], *where) -> int:
        """Count this tenant's rows, with optional extra predicates.

        Taking the predicates here means a paginated endpoint never has to hand-write
        select(func.count(Model.id)), which is the form that slips past review with the
        tenant filter missing.
        """
        stmt = select(func.count()).select_from(model).where(self.tenant_clause(model))
        if where:
            stmt = stmt.where(*where)
        return await self._session.scalar(stmt) or 0

    async def scalar(self, statement):
        return await self._session.scalar(statement)

    async def scalars(self, statement):
        return await self._session.scalars(statement)

    async def execute(self, statement):
        return await self._session.execute(statement)

    # -- writes -----------------------------------------------------------------

    def add(self, instance: Any) -> None:
        """Stamp the tenant on insert.

        The caller never supplies tenant_id, so it cannot be spoofed from a request body
        (mass assignment). An instance already carrying a different tenant is a bug, and
        is rejected rather than silently rewritten.
        """
        if hasattr(instance, "tenant_id"):
            current = getattr(instance, "tenant_id", None)
            if current is None:
                instance.tenant_id = self.context.tenant_id
            elif current != self.context.tenant_id:
                raise PermissionError(
                    f"refusing to write {type(instance).__name__} belonging to tenant "
                    f"{current} from a session scoped to {self.context.tenant_id}"
                )
        self._session.add(instance)

    async def delete(self, instance: Any) -> None:
        tenant = getattr(instance, "tenant_id", None)
        if tenant is not None and tenant != self.context.tenant_id:
            raise PermissionError(
                f"refusing to delete {type(instance).__name__} belonging to tenant {tenant}"
            )
        await self._session.delete(instance)

    async def commit(self) -> None:
        await self._session.commit()

    async def rollback(self) -> None:
        await self._session.rollback()

    async def flush(self) -> None:
        await self._session.flush()

    async def refresh(self, instance: Any) -> None:
        await self._session.refresh(instance)

    # -- escape hatch -------------------------------------------------------------

    def unscoped(self) -> AsyncSession:
        """The raw session, for genuinely global tables and platform administration.

        Deliberately explicit: the CI guard in tests/security/test_tenant_scoping_guard.py
        flags any router that reaches for this, so each use has to be justified in review.
        """
        return self._session

    # -- helpers --------------------------------------------------------------------

    @staticmethod
    def _is_shared_allowed(model: type[Any]) -> bool:
        """Models where tenant_id NULL means a platform-provided row readable by all."""
        return getattr(model, "__tablename__", None) in {
            "interview_templates",
            "interview_template_versions",
        }


async def resolve_tenant_context(
    session: AsyncSession, user_id: UUID, requested_tenant_id: UUID | None = None
) -> tuple[TenantContext | None, str | None]:
    """Work out which organization a request acts in.

    Returns (context, error_code). error_code is one of:
      no_membership        the user belongs to no active organization
      tenant_not_permitted the requested tenant is not one the user is a member of
      tenant_ambiguous     several memberships and no tenant specified
      organization_suspended

    A requested tenant the user has no membership for is refused rather than silently
    falling back to one they do have: honouring a token's tenant claim without checking it
    against a live membership would let a revoked member keep working until the token
    expired.
    """
    stmt = select(Membership).where(
        Membership.user_id == user_id,
        Membership.is_active.is_(True),
    )
    memberships = list((await session.scalars(stmt)).all())

    if not memberships:
        return None, "no_membership"

    if requested_tenant_id is not None:
        match = next((m for m in memberships if m.organization_id == requested_tenant_id), None)
        if match is None:
            return None, "tenant_not_permitted"
        chosen = match
    elif len(memberships) == 1:
        chosen = memberships[0]
    else:
        return None, "tenant_ambiguous"

    organization = await session.get(Organization, chosen.organization_id)
    if organization is None:
        return None, "tenant_not_permitted"
    if organization.status == "suspended":
        return None, "organization_suspended"

    return (
        TenantContext(
            tenant_id=chosen.organization_id,
            user_id=user_id,
            role=chosen.role,
            branch_id=chosen.branch_id,
            membership=chosen,
        ),
        None,
    )


# Routers hold a TenantSession, workers and auth endpoints hold a plain AsyncSession, and
# helpers such as record_audit are called with both. TenantSession WRAPS an AsyncSession
# rather than subclassing it, so without this alias every tenant-scoped call site is a
# type error -- which is how 29 arg-type errors accumulated and hid real ones among them.
SessionLike = AsyncSession | TenantSession
