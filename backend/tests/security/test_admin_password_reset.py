"""Administrator-initiated password reset (closes the lockout gap).

The endpoint exists because a forgotten password was previously unrecoverable: no mail
server, so the self-service reset issues a token that reaches nobody, and no other route
back in.

An endpoint that lets one account take over another is exactly the kind that needs its
limits tested rather than described, so these cover the escalation path, the tenant
boundary, and the two things that make the action visible afterwards.
"""

import uuid

import pytest
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.models import AuditEvent, Membership, Notification, OrgRole, RefreshSession, User
from tests.conftest import ADMIN_CREDENTIALS

NEW_PASSWORD = "ReplacementPassword123!"


async def _login(client, email, password):
    r = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return r.json()


async def _headers(client, email, password):
    return {"Authorization": f"Bearer {(await _login(client, email, password))['access_token']}"}


@pytest.fixture
async def admin_headers(client):
    return await _headers(client, **ADMIN_CREDENTIALS)


@pytest.fixture
async def teacher(client, admin_headers):
    email = f"teacher-{uuid.uuid4().hex[:8]}@dps.edu.pk"
    password = "OriginalPassword123!"
    r = await client.post(
        "/api/v1/auth/users",
        headers=admin_headers,
        json={"email": email, "full_name": "Locked Out Teacher", "password": password, "role": "interviewer"},
    )
    assert r.status_code in (200, 201), r.text
    return {"id": r.json()["id"], "email": email, "password": password}


async def test_a_locked_out_teacher_can_be_given_a_new_password(client, admin_headers, teacher):
    """The case the endpoint exists for, end to end."""
    r = await client.post(
        f"/api/v1/auth/users/{teacher['id']}/reset-password",
        headers=admin_headers,
        json={"new_password": NEW_PASSWORD},
    )
    assert r.status_code == 200, r.text
    # The password must never come back in the response.
    assert NEW_PASSWORD not in r.text

    assert (await _login(client, teacher["email"], NEW_PASSWORD))["access_token"]

    old = await client.post(
        "/api/v1/auth/login", json={"email": teacher["email"], "password": teacher["password"]}
    )
    assert old.status_code == 401


async def test_the_teachers_other_sessions_are_revoked(client, admin_headers, teacher):
    """A session open on a lost phone must not outlive the password protecting it."""
    await _login(client, teacher["email"], teacher["password"])

    async with SessionLocal() as db:
        live_before = (await db.scalars(
            select(RefreshSession).where(
                RefreshSession.user_id == uuid.UUID(teacher["id"]),
                RefreshSession.revoked_at.is_(None),
            )
        )).all()
    assert live_before, "the login should have created a refresh session"

    await client.post(
        f"/api/v1/auth/users/{teacher['id']}/reset-password",
        headers=admin_headers,
        json={"new_password": NEW_PASSWORD},
    )

    async with SessionLocal() as db:
        live_after = (await db.scalars(
            select(RefreshSession).where(
                RefreshSession.user_id == uuid.UUID(teacher["id"]),
                RefreshSession.revoked_at.is_(None),
            )
        )).all()
    assert live_after == []


async def test_the_owner_is_told_and_the_action_is_audited(client, admin_headers, teacher):
    """What keeps this endpoint honest.

    An administrator who resets an account in order to use it must not be able to do so
    quietly. The notification reaches the owner regardless of their preferences, and the
    audit entry names the administrator.
    """
    await client.post(
        f"/api/v1/auth/users/{teacher['id']}/reset-password",
        headers=admin_headers,
        json={"new_password": NEW_PASSWORD},
    )

    async with SessionLocal() as db:
        note = await db.scalar(
            select(Notification).where(Notification.user_id == uuid.UUID(teacher["id"]))
        )
        assert note is not None, "the owner was not told their password changed"
        assert note.event == "account.security"
        assert NEW_PASSWORD not in note.body

        entry = await db.scalar(
            select(AuditEvent).where(AuditEvent.action == "user.password_reset_by_admin")
        )
        assert entry is not None, "the reset was not recorded in the audit log"
        assert NEW_PASSWORD not in str(entry.metadata_json)


async def test_an_administrator_cannot_reset_a_platform_administrator(client, admin_headers, teacher):
    """The escalation this endpoint would otherwise create.

    A school administrator who could reset a super administrator would simply take the
    platform: set a password, sign in, hold every permission. Promoting the teacher to
    super_admin is the most direct way to put a real target in front of the check.
    """
    async with SessionLocal() as db:
        membership = await db.scalar(
            select(Membership).where(Membership.user_id == uuid.UUID(teacher["id"]))
        )
        assert membership is not None
        membership.role = OrgRole.SUPER_ADMIN.value
        await db.commit()

    r = await client.post(
        f"/api/v1/auth/users/{teacher['id']}/reset-password",
        headers=admin_headers,
        json={"new_password": NEW_PASSWORD},
    )
    assert r.status_code == 403, r.text

    # And the password genuinely did not change.
    assert (await _login(client, teacher["email"], teacher["password"]))["access_token"]


async def test_a_user_outside_the_organization_is_not_even_acknowledged(client, admin_headers):
    """A 404 rather than a 403: whether an account exists at another school is not this
    administrator's to learn."""
    async with SessionLocal() as db:
        outsider = User(
            email=f"outsider-{uuid.uuid4().hex[:8]}@other-school.edu.pk",
            full_name="Another School",
            password_hash="x" * 20,
            role="interviewer",
            is_active=True,
        )
        db.add(outsider)
        await db.commit()
        outsider_id = str(outsider.id)

    r = await client.post(
        f"/api/v1/auth/users/{outsider_id}/reset-password",
        headers=admin_headers,
        json={"new_password": NEW_PASSWORD},
    )
    assert r.status_code == 404
    assert "another" not in r.text.lower()


async def test_an_interviewer_cannot_reset_anyones_password(client, teacher):
    """Staff management is not an interviewer's to do."""
    headers = await _headers(client, teacher["email"], teacher["password"])
    r = await client.post(
        f"/api/v1/auth/users/{teacher['id']}/reset-password",
        headers=headers,
        json={"new_password": NEW_PASSWORD},
    )
    assert r.status_code == 403


async def test_a_short_password_is_refused(client, admin_headers, teacher):
    r = await client.post(
        f"/api/v1/auth/users/{teacher['id']}/reset-password",
        headers=admin_headers,
        json={"new_password": "short"},
    )
    assert r.status_code == 422
