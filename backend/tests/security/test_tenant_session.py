"""TenantSession isolation tests (multi-tenancy phase 3).

These are the tests that matter most in the whole suite. One missing tenant filter is a
cross-school data leak, and the symptom is a principal seeing another school's candidate
-- which nobody notices until it has already happened.
"""

import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.base import Base
from app.db.tenant_session import (
    NotTenantOwned,
    TenantContext,
    TenantSession,
    resolve_tenant_context,
)
from app.models.models import (
    Candidate,
    Interview,
    InterviewStatus,
    Membership,
    Organization,
    OrgRole,
    Role,
    User,
)


@pytest.fixture
async def session_factory(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/tenant-session.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    yield factory
    await engine.dispose()


@pytest.fixture
async def two_schools(session_factory):
    """Two complete organizations with one candidate and one interview each."""
    async with session_factory() as db:
        data = {}
        for key, name in (("a", "School A"), ("b", "School B")):
            org = Organization(name=name, slug=name.lower().replace(" ", "-"), status="active")
            db.add(org)
            await db.flush()

            user = User(
                email=f"staff@{key}.example.com", full_name=f"Staff {key}",
                password_hash="x", role=Role.INTERVIEWER.value,
            )
            db.add(user)
            await db.flush()

            db.add(Membership(
                user_id=user.id, organization_id=org.id,
                role=OrgRole.INTERVIEWER.value, is_active=True,
            ))

            candidate = Candidate(
                reference_number=f"DPS-{key.upper()}-1", name=f"Candidate {key}",
                metadata_json={}, created_by=user.id, tenant_id=org.id,
            )
            db.add(candidate)
            await db.flush()

            interview = Interview(
                candidate_id=candidate.id, interviewer_id=user.id,
                status=InterviewStatus.DRAFT.value, tenant_id=org.id,
            )
            db.add(interview)
            await db.flush()

            data[key] = {"org": org, "user": user, "candidate": candidate, "interview": interview}
        await db.commit()
        return data


def _context(org_id, user_id, role=OrgRole.INTERVIEWER.value, branch_id=None):
    return TenantContext(tenant_id=org_id, user_id=user_id, role=role, branch_id=branch_id)


# --- the core isolation guarantee -------------------------------------------------


async def test_cannot_get_another_tenants_candidate(session_factory, two_schools):
    """Journey E from spec section 25: School A asks for School B's record by ID."""
    a, b = two_schools["a"], two_schools["b"]
    async with session_factory() as db:
        scoped = TenantSession(db, _context(a["org"].id, a["user"].id))

        own = await scoped.get(Candidate, a["candidate"].id)
        assert own is not None, "a tenant must still reach its own records"

        other = await scoped.get(Candidate, b["candidate"].id)
        assert other is None, "School A reached School B's candidate"


async def test_cannot_get_another_tenants_interview(session_factory, two_schools):
    a, b = two_schools["a"], two_schools["b"]
    async with session_factory() as db:
        scoped = TenantSession(db, _context(a["org"].id, a["user"].id))
        assert await scoped.get(Interview, a["interview"].id) is not None
        assert await scoped.get(Interview, b["interview"].id) is None


async def test_list_never_includes_another_tenants_rows(session_factory, two_schools):
    """The leak that matters most in practice: a list endpoint without a filter."""
    a, b = two_schools["a"], two_schools["b"]
    async with session_factory() as db:
        scoped = TenantSession(db, _context(a["org"].id, a["user"].id))
        rows = await scoped.list(Candidate, limit=100)
        ids = {r.id for r in rows}
        assert a["candidate"].id in ids
        assert b["candidate"].id not in ids, "School B's candidate appeared in School A's list"
        assert {r.tenant_id for r in rows} == {a["org"].id}


async def test_count_is_tenant_scoped(session_factory, two_schools):
    a = two_schools["a"]
    async with session_factory() as db:
        scoped = TenantSession(db, _context(a["org"].id, a["user"].id))
        assert await scoped.count(Candidate) == 1, "count leaked across tenants"


async def test_select_helper_is_filtered(session_factory, two_schools):
    a, b = two_schools["a"], two_schools["b"]
    async with session_factory() as db:
        scoped = TenantSession(db, _context(a["org"].id, a["user"].id))
        rows = list((await db.scalars(scoped.select(Candidate))).all())
        assert {r.id for r in rows} == {a["candidate"].id}
        assert b["candidate"].id not in {r.id for r in rows}


# --- writes -----------------------------------------------------------------------


async def test_add_stamps_the_tenant(session_factory, two_schools):
    """The caller never supplies tenant_id, so a request body cannot spoof it."""
    a = two_schools["a"]
    async with session_factory() as db:
        scoped = TenantSession(db, _context(a["org"].id, a["user"].id))
        candidate = Candidate(
            reference_number="DPS-NEW-1", name="New", metadata_json={},
            created_by=a["user"].id,
        )
        assert candidate.tenant_id is None
        scoped.add(candidate)
        assert candidate.tenant_id == a["org"].id
        await scoped.commit()


async def test_add_refuses_a_foreign_tenant_id(session_factory, two_schools):
    """Mass assignment: a body carrying another tenant's id must be rejected, not rewritten."""
    a, b = two_schools["a"], two_schools["b"]
    async with session_factory() as db:
        scoped = TenantSession(db, _context(a["org"].id, a["user"].id))
        candidate = Candidate(
            reference_number="DPS-EVIL-1", name="Evil", metadata_json={},
            created_by=a["user"].id, tenant_id=b["org"].id,
        )
        with pytest.raises(PermissionError):
            scoped.add(candidate)


async def test_delete_refuses_a_foreign_row(session_factory, two_schools):
    a, b = two_schools["a"], two_schools["b"]
    async with session_factory() as db:
        scoped = TenantSession(db, _context(a["org"].id, a["user"].id))
        foreign = await db.get(Candidate, b["candidate"].id)
        with pytest.raises(PermissionError):
            await scoped.delete(foreign)


# --- misuse is loud ----------------------------------------------------------------


async def test_global_model_through_a_tenant_method_raises(session_factory, two_schools):
    """User is deliberately global. Asking for it tenant-scoped is a programming error."""
    a = two_schools["a"]
    async with session_factory() as db:
        scoped = TenantSession(db, _context(a["org"].id, a["user"].id))
        with pytest.raises(NotTenantOwned):
            await scoped.get(User, a["user"].id)
        with pytest.raises(NotTenantOwned):
            scoped.select(User)


async def test_unscoped_is_available_but_explicit(session_factory, two_schools):
    a = two_schools["a"]
    async with session_factory() as db:
        scoped = TenantSession(db, _context(a["org"].id, a["user"].id))
        raw = scoped.unscoped()
        assert isinstance(raw, AsyncSession)
        assert await raw.get(User, a["user"].id) is not None


# --- tenant resolution ---------------------------------------------------------------


async def test_resolve_rejects_a_tenant_the_user_does_not_belong_to(session_factory, two_schools):
    """Honouring a token's tenant claim without checking a live membership would let a
    revoked member keep working until the token expired."""
    a, b = two_schools["a"], two_schools["b"]
    async with session_factory() as db:
        context, error = await resolve_tenant_context(db, a["user"].id, b["org"].id)
        assert context is None
        assert error == "tenant_not_permitted"


async def test_resolve_uses_the_sole_membership(session_factory, two_schools):
    a = two_schools["a"]
    async with session_factory() as db:
        context, error = await resolve_tenant_context(db, a["user"].id, None)
        assert error is None
        assert context.tenant_id == a["org"].id
        assert context.role == OrgRole.INTERVIEWER.value


async def test_resolve_reports_no_membership(session_factory):
    async with session_factory() as db:
        user = User(email="nobody@example.com", full_name="Nobody", password_hash="x",
                    role=Role.INTERVIEWER.value)
        db.add(user)
        await db.commit()
        context, error = await resolve_tenant_context(db, user.id, None)
        assert context is None
        assert error == "no_membership"


async def test_resolve_is_ambiguous_with_several_memberships(session_factory, two_schools):
    """Two organizations and no choice made: the client must pick, not the server."""
    a, b = two_schools["a"], two_schools["b"]
    async with session_factory() as db:
        db.add(Membership(user_id=a["user"].id, organization_id=b["org"].id,
                          role=OrgRole.REVIEWER.value, is_active=True))
        await db.commit()
        context, error = await resolve_tenant_context(db, a["user"].id, None)
        assert context is None
        assert error == "tenant_ambiguous"
        # Naming one of them resolves it.
        context, error = await resolve_tenant_context(db, a["user"].id, b["org"].id)
        assert error is None
        assert context.tenant_id == b["org"].id
        assert context.role == OrgRole.REVIEWER.value


async def test_resolve_ignores_an_inactive_membership(session_factory, two_schools):
    """Deactivating a member must take effect immediately, not at token expiry."""
    a = two_schools["a"]
    async with session_factory() as db:
        membership = await db.scalar(
            Membership.__table__.select().where(Membership.user_id == a["user"].id)
        )
        await db.execute(
            Membership.__table__.update()
            .where(Membership.user_id == a["user"].id)
            .values(is_active=False)
        )
        await db.commit()
        assert membership is not None
        context, error = await resolve_tenant_context(db, a["user"].id, None)
        assert context is None
        assert error == "no_membership"


async def test_resolve_refuses_a_suspended_organization(session_factory, two_schools):
    a = two_schools["a"]
    async with session_factory() as db:
        await db.execute(
            Organization.__table__.update()
            .where(Organization.id == a["org"].id)
            .values(status="suspended")
        )
        await db.commit()
        context, error = await resolve_tenant_context(db, a["user"].id, None)
        assert context is None
        assert error == "organization_suspended"


async def test_unknown_tenant_is_refused(session_factory, two_schools):
    a = two_schools["a"]
    async with session_factory() as db:
        context, error = await resolve_tenant_context(db, a["user"].id, uuid.uuid4())
        assert context is None
        assert error == "tenant_not_permitted"


def test_branch_scope_flag():
    branch = uuid.uuid4()
    assert _context(uuid.uuid4(), uuid.uuid4(), branch_id=branch).is_branch_scoped
    assert not _context(uuid.uuid4(), uuid.uuid4()).is_branch_scoped
