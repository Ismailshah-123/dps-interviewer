"""The platform router is the one place that reads across every tenant.

A scoping mistake in any other router leaks between two schools. A mistake here leaks
every school at once, so its access control is tested rather than assumed -- and so is
the promise that it returns counts and never content.
"""

import uuid

import pytest
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.models import Membership, OrgRole
from app.services.permissions import Permission, permissions_for
from tests.conftest import ADMIN_CREDENTIALS

PLATFORM_ENDPOINTS = ["/api/v1/platform/stats", "/api/v1/platform/organizations"]


async def _login(client, email: str, password: str) -> dict[str, str]:
    r = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.mark.parametrize("path", PLATFORM_ENDPOINTS)
async def test_platform_endpoints_require_authentication(client, path):
    assert (await client.get(path)).status_code in (401, 403)


@pytest.mark.parametrize("path", PLATFORM_ENDPOINTS)
async def test_a_school_administrator_is_refused(client, path):
    """The seeded admin runs ONE school. Platform authority is a different thing.

    This is the realistic escalation: the most privileged account a school has is still
    not an operator of the platform, and must not be able to enumerate other schools.
    """
    headers = await _login(client, **ADMIN_CREDENTIALS)
    assert (await client.get(path, headers=headers)).status_code == 403


@pytest.mark.parametrize("path", PLATFORM_ENDPOINTS)
async def test_an_interviewer_is_refused(client, path):
    headers = await _login(client, **ADMIN_CREDENTIALS)
    email = f"plat-{uuid.uuid4().hex[:8]}@dps.edu.pk"
    password = "StaffPassword123!"
    created = await client.post(
        "/api/v1/auth/users",
        headers=headers,
        json={"email": email, "full_name": "Interviewer", "password": password, "role": "interviewer"},
    )
    assert created.status_code in (200, 201), created.text
    staff_headers = await _login(client, email, password)
    assert (await client.get(path, headers=staff_headers)).status_code == 403


async def test_only_super_admin_holds_platform_permissions():
    """Pins the permission matrix itself.

    If a future edit granted a platform permission to a school role, the endpoint tests
    above would still pass -- they assert on the roles that exist today. This asserts on
    the rule.
    """
    platform_permissions = {
        Permission.PLATFORM_ORGANIZATIONS,
        Permission.PLATFORM_SUBSCRIPTIONS,
        Permission.PLATFORM_HEALTH,
    }
    for role in OrgRole:
        granted = permissions_for(role.value) & platform_permissions
        if role is OrgRole.SUPER_ADMIN:
            assert granted == platform_permissions, "super admin lost platform authority"
        else:
            assert granted == set(), f"{role.value} must not hold platform permissions: {granted}"


async def test_super_admin_sees_platform_stats_but_no_tenant_content(client):
    """The operator view must stay counts-only.

    Promoting the seeded admin to super_admin is the least artificial way to reach this:
    it exercises the real permission lookup through Membership rather than stubbing it.
    """
    headers = await _login(client, **ADMIN_CREDENTIALS)
    async with SessionLocal() as db:
        membership = await db.scalar(select(Membership).limit(1))
        assert membership is not None, "the seed should create a membership"
        previous = membership.role
        membership.role = OrgRole.SUPER_ADMIN.value
        await db.commit()

    try:
        response = await client.get("/api/v1/platform/stats", headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()

        assert set(body) == {"organizations", "users", "interviews", "schools", "generated_at"}
        assert isinstance(body["organizations"]["total"], int)
        assert isinstance(body["interviews"]["by_status"], dict)

        # Counts only. If any of these ever appear, the operator view has become a way to
        # read school data without belonging to the school.
        forbidden = ("transcript", "summary", "candidate_name", "reference_number", "email")
        serialized = response.text.lower()
        for term in forbidden:
            assert term not in serialized, f"platform stats leaked {term}"

        for school in body["schools"]:
            assert set(school) == {"id", "name", "status", "interviews"}
    finally:
        async with SessionLocal() as db:
            membership = await db.scalar(select(Membership).limit(1))
            if membership is not None:
                membership.role = previous
                await db.commit()
