"""School onboarding, branches and staff invitations.

Covers three spec section 31 acceptance criteria that previously had no API at all --
an organization could only be created by a migration or the first-boot seed:

    School onboarding works.
    Staff invitation works.
    Role assignment works.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.models import (
    Invitation,
    InvitationStatus,
    Membership,
    OrgRole,
    Organization,
    User,
)
from tests.conftest import ADMIN_CREDENTIALS

PASSWORD = "OnboardingPassword123!"


async def _login(client, email, password=PASSWORD):
    r = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture
async def school_admin(client):
    """The seeded default administrator, who holds school_admin in the default org."""
    return await _login(client, ADMIN_CREDENTIALS["email"], ADMIN_CREDENTIALS["password"])


@pytest.fixture
async def super_admin(client):
    """A platform super admin. Only this role may onboard a new organization."""
    suffix = uuid.uuid4().hex[:8]
    email = f"super-{suffix}@platform.example.com"

    from app.core.security import hash_password
    from app.models.models import Role

    async with SessionLocal() as db:
        organization = await db.scalar(select(Organization).where(Organization.slug == "dps"))
        user = User(email=email, full_name="Platform Super Admin",
                    password_hash=hash_password(PASSWORD), role=Role.ADMIN.value)
        db.add(user)
        await db.flush()
        db.add(Membership(user_id=user.id, organization_id=organization.id,
                          role=OrgRole.SUPER_ADMIN.value, is_active=True))
        await db.commit()

    return await _login(client, email)


# --- onboarding -----------------------------------------------------------------


async def test_school_onboarding_creates_a_usable_organization(client, super_admin):
    """The new administrator must be able to sign in and work immediately.

    An organization without a working administrator is a half-created tenant, which is
    worse than none: it looks onboarded and cannot be administered.
    """
    suffix = uuid.uuid4().hex[:8]
    admin_email = f"head-{suffix}@newschool.example.com"

    response = await client.post(
        "/api/v1/organizations",
        headers=super_admin,
        json={
            "name": f"New School {suffix}",
            "slug": f"new-school-{suffix}",
            "branch_name": "Main Campus",
            "admin_email": admin_email,
            "admin_full_name": "Head Teacher",
            "admin_password": PASSWORD,
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["slug"] == f"new-school-{suffix}"
    assert body["status"] == "trial"

    # The whole point: the new administrator can sign in and reach their organization.
    new_headers = await _login(client, admin_email)
    me = await client.get("/api/v1/organizations/me", headers=new_headers)
    assert me.status_code == 200, me.text
    assert me.json()["slug"] == f"new-school-{suffix}"
    assert me.json()["role"] == OrgRole.SCHOOL_ADMIN.value
    assert [b["name"] for b in me.json()["branches"]] == ["Main Campus"]


async def test_a_school_admin_cannot_onboard_another_organization(client, school_admin):
    """Creating tenants is platform authority, not something a customer may do."""
    response = await client.post(
        "/api/v1/organizations",
        headers=school_admin,
        json={
            "name": "Sneaky School", "slug": f"sneaky-{uuid.uuid4().hex[:6]}",
            "admin_email": f"sneaky-{uuid.uuid4().hex[:6]}@example.com",
            "admin_full_name": "Sneaky", "admin_password": PASSWORD,
        },
    )
    assert response.status_code == 403, response.text
    assert "platform:organizations" in response.json()["detail"]


async def test_duplicate_slug_is_refused(client, super_admin):
    payload = {
        "name": "Duplicate", "slug": "dps",  # the seeded default organization
        "admin_email": f"dup-{uuid.uuid4().hex[:6]}@example.com",
        "admin_full_name": "Dup", "admin_password": PASSWORD,
    }
    response = await client.post("/api/v1/organizations", headers=super_admin, json=payload)
    assert response.status_code == 409, response.text


async def test_onboarding_rolls_back_when_the_admin_email_exists(client, super_admin):
    """A refused onboarding must not leave a stray organization behind."""
    slug = f"halfmade-{uuid.uuid4().hex[:6]}"
    response = await client.post(
        "/api/v1/organizations",
        headers=super_admin,
        json={
            "name": "Half Made", "slug": slug,
            "admin_email": ADMIN_CREDENTIALS["email"],  # already exists
            "admin_full_name": "Clash", "admin_password": PASSWORD,
        },
    )
    assert response.status_code == 409, response.text

    async with SessionLocal() as db:
        leftover = await db.scalar(select(Organization).where(Organization.slug == slug))
        assert leftover is None, "a refused onboarding left an organization behind"


# --- branding and settings ----------------------------------------------------------


async def test_school_admin_can_update_branding_and_retention(client, school_admin):
    response = await client.patch(
        "/api/v1/organizations/me",
        headers=school_admin,
        json={"primary_color": "#14532d", "secondary_color": "#d4a017",
              "recording_retention_days": 7, "report_retention_days": 90},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["primary_color"] == "#14532d"
    assert body["recording_retention_days"] == 7
    assert body["report_retention_days"] == 90


async def test_branding_update_cannot_target_another_organization(client, school_admin):
    """The tenant comes from the caller's membership, never from the request body."""
    before = (await client.get("/api/v1/organizations/me", headers=school_admin)).json()
    # No field in the payload can redirect this at another organization.
    response = await client.patch(
        "/api/v1/organizations/me",
        headers=school_admin,
        json={"name": "Renamed"},
    )
    assert response.status_code == 200
    assert response.json()["id"] == before["id"]


# --- staff invitations ---------------------------------------------------------------


async def test_staff_invitation_round_trip(client, school_admin):
    """Invite, accept, and the new member can reach the organization in their role."""
    email = f"invitee-{uuid.uuid4().hex[:8]}@dps.example.com"

    invite = await client.post(
        "/api/v1/organizations/me/invitations",
        headers=school_admin,
        json={"email": email, "role": OrgRole.PRINCIPAL.value},
    )
    assert invite.status_code == 201, invite.text
    token = invite.json()["token"]

    accept = await client.post(
        "/api/v1/auth/invitations/accept",
        json={"token": token, "full_name": "Invited Principal", "password": PASSWORD},
    )
    assert accept.status_code == 201, accept.text
    assert accept.json()["role"] == OrgRole.PRINCIPAL.value

    headers = await _login(client, email)
    me = await client.get("/api/v1/organizations/me", headers=headers)
    assert me.status_code == 200, me.text
    assert me.json()["role"] == OrgRole.PRINCIPAL.value


async def test_only_the_token_hash_is_stored(client, school_admin):
    """A readable invitation token in the database is a standing account takeover."""
    email = f"hashcheck-{uuid.uuid4().hex[:8]}@dps.example.com"
    invite = await client.post(
        "/api/v1/organizations/me/invitations",
        headers=school_admin,
        json={"email": email, "role": OrgRole.INTERVIEWER.value},
    )
    token = invite.json()["token"]

    async with SessionLocal() as db:
        stored = await db.scalar(select(Invitation).where(Invitation.email == email))
        assert stored is not None
        assert stored.token_hash != token
        assert token not in stored.token_hash


async def test_an_invitation_cannot_be_reused(client, school_admin):
    email = f"reuse-{uuid.uuid4().hex[:8]}@dps.example.com"
    invite = await client.post(
        "/api/v1/organizations/me/invitations",
        headers=school_admin,
        json={"email": email, "role": OrgRole.INTERVIEWER.value},
    )
    token = invite.json()["token"]

    first = await client.post("/api/v1/auth/invitations/accept",
                              json={"token": token, "full_name": "First", "password": PASSWORD})
    assert first.status_code == 201

    second = await client.post("/api/v1/auth/invitations/accept",
                               json={"token": token, "full_name": "Second", "password": PASSWORD})
    assert second.status_code == 400, second.text


async def test_an_expired_invitation_is_refused(client, school_admin):
    email = f"expired-{uuid.uuid4().hex[:8]}@dps.example.com"
    invite = await client.post(
        "/api/v1/organizations/me/invitations",
        headers=school_admin,
        json={"email": email, "role": OrgRole.INTERVIEWER.value},
    )
    token = invite.json()["token"]

    async with SessionLocal() as db:
        stored = await db.scalar(select(Invitation).where(Invitation.email == email))
        stored.expires_at = datetime.now(UTC) - timedelta(days=1)
        await db.commit()

    response = await client.post("/api/v1/auth/invitations/accept",
                                 json={"token": token, "full_name": "Late", "password": PASSWORD})
    assert response.status_code == 400, response.text


async def test_a_revoked_invitation_is_refused(client, school_admin):
    email = f"revoked-{uuid.uuid4().hex[:8]}@dps.example.com"
    invite = await client.post(
        "/api/v1/organizations/me/invitations",
        headers=school_admin,
        json={"email": email, "role": OrgRole.INTERVIEWER.value},
    )
    token = invite.json()["token"]
    invitation_id = invite.json()["id"]

    revoke = await client.post(
        f"/api/v1/organizations/me/invitations/{invitation_id}/revoke", headers=school_admin
    )
    assert revoke.status_code == 200, revoke.text

    response = await client.post("/api/v1/auth/invitations/accept",
                                 json={"token": token, "full_name": "Revoked", "password": PASSWORD})
    assert response.status_code == 400, response.text


async def test_every_invalid_token_gets_the_same_message(client, school_admin):
    """Distinguishing absent from expired from used would let one token probe for others."""
    messages = set()

    absent = await client.post("/api/v1/auth/invitations/accept",
                               json={"token": "a" * 50, "full_name": "X", "password": PASSWORD})
    messages.add(absent.json()["detail"])

    email = f"sameness-{uuid.uuid4().hex[:8]}@dps.example.com"
    invite = await client.post("/api/v1/organizations/me/invitations", headers=school_admin,
                               json={"email": email, "role": OrgRole.INTERVIEWER.value})
    token = invite.json()["token"]
    await client.post(f"/api/v1/organizations/me/invitations/{invite.json()['id']}/revoke",
                      headers=school_admin)
    revoked = await client.post("/api/v1/auth/invitations/accept",
                                json={"token": token, "full_name": "X", "password": PASSWORD})
    messages.add(revoked.json()["detail"])

    assert len(messages) == 1, f"the failure message varies by cause: {messages}"


async def test_an_organization_cannot_grant_platform_authority(client, school_admin):
    """Super admin is platform authority; a customer must not be able to mint one."""
    response = await client.post(
        "/api/v1/organizations/me/invitations",
        headers=school_admin,
        json={"email": f"escalate-{uuid.uuid4().hex[:6]}@dps.example.com",
              "role": OrgRole.SUPER_ADMIN.value},
    )
    assert response.status_code == 403, response.text


async def test_an_interviewer_cannot_invite_staff(client, school_admin):
    """STAFF_INVITE belongs to the school administrator alone."""
    email = f"plain-{uuid.uuid4().hex[:8]}@dps.example.com"
    invite = await client.post("/api/v1/organizations/me/invitations", headers=school_admin,
                               json={"email": email, "role": OrgRole.INTERVIEWER.value})
    await client.post("/api/v1/auth/invitations/accept",
                      json={"token": invite.json()["token"], "full_name": "Plain",
                            "password": PASSWORD})
    headers = await _login(client, email)

    response = await client.post(
        "/api/v1/organizations/me/invitations",
        headers=headers,
        json={"email": f"nope-{uuid.uuid4().hex[:6]}@dps.example.com",
              "role": OrgRole.INTERVIEWER.value},
    )
    assert response.status_code == 403, response.text
    assert "staff:invite" in response.json()["detail"]


async def test_inviting_an_existing_member_is_refused(client, school_admin):
    response = await client.post(
        "/api/v1/organizations/me/invitations",
        headers=school_admin,
        json={"email": ADMIN_CREDENTIALS["email"], "role": OrgRole.INTERVIEWER.value},
    )
    assert response.status_code == 409, response.text


async def test_duplicate_pending_invitation_is_refused(client, school_admin):
    email = f"dup-invite-{uuid.uuid4().hex[:8]}@dps.example.com"
    payload = {"email": email, "role": OrgRole.INTERVIEWER.value}
    first = await client.post("/api/v1/organizations/me/invitations", headers=school_admin, json=payload)
    assert first.status_code == 201
    second = await client.post("/api/v1/organizations/me/invitations", headers=school_admin, json=payload)
    assert second.status_code == 409, second.text


# --- branches -------------------------------------------------------------------------


async def test_branch_creation_and_duplicate_name(client, school_admin):
    me = (await client.get("/api/v1/organizations/me", headers=school_admin)).json()
    school_id = me["schools"][0]["id"]
    name = f"Campus {uuid.uuid4().hex[:6]}"

    created = await client.post("/api/v1/organizations/me/branches", headers=school_admin,
                                json={"school_id": school_id, "name": name})
    assert created.status_code == 201, created.text

    duplicate = await client.post("/api/v1/organizations/me/branches", headers=school_admin,
                                  json={"school_id": school_id, "name": name})
    assert duplicate.status_code == 409, duplicate.text


async def test_branch_cannot_be_added_to_another_organizations_school(client, school_admin, super_admin):
    """A school id from another organization must read as absent, not forbidden."""
    suffix = uuid.uuid4().hex[:8]
    created = await client.post(
        "/api/v1/organizations", headers=super_admin,
        json={"name": f"Other {suffix}", "slug": f"other-{suffix}",
              "admin_email": f"other-{suffix}@example.com", "admin_full_name": "Other",
              "admin_password": PASSWORD},
    )
    assert created.status_code == 201, created.text
    foreign_school_id = created.json()["school_id"]

    response = await client.post("/api/v1/organizations/me/branches", headers=school_admin,
                                 json={"school_id": foreign_school_id, "name": "Intruder"})
    assert response.status_code == 404, response.text
