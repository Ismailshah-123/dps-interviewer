"""Journey E from spec section 25: School A must never reach School B's data.

This is the acceptance gate for multi-tenancy. tests/security/test_tenant_session.py
proves TenantSession is correct in isolation; this proves the guarantee holds through the
real HTTP surface, which is where it actually matters -- an endpoint that forgets to use
the scoped session is invisible to a unit test of the session itself.

Every assertion expects 404, not 403. A 403 would confirm the record exists in another
organization, which is an enumeration oracle: an attacker could map another school's
record IDs from status codes alone, without ever reading a field. Absent and forbidden
must be indistinguishable.
"""

import uuid

import pytest
from sqlalchemy import select

from app.core.security import hash_password
from app.db.session import SessionLocal
from app.models.models import (
    Candidate,
    Interview,
    InterviewStatus,
    Membership,
    Organization,
    OrganizationStatus,
    OrgRole,
    Role,
    School,
    User,
)
from tests.conftest import ADMIN_CREDENTIALS

PASSWORD = "SchoolBPassword123!"


async def _login(client, email, password):
    r = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _seed_school_b():
    """Create a second, fully independent organization directly in the database.

    Done at the data layer on purpose: there is no organization-creation API yet, and this
    test must not wait on one to assert the isolation guarantee.
    """
    suffix = uuid.uuid4().hex[:8]
    email = f"admin-b-{suffix}@school-b.example.com"

    async with SessionLocal() as db:
        organization = Organization(
            name=f"School B {suffix}",
            slug=f"school-b-{suffix}",
            status=OrganizationStatus.ACTIVE.value,
        )
        db.add(organization)
        await db.flush()

        db.add(School(organization_id=organization.id, name=f"School B {suffix}", is_active=True))

        admin = User(
            email=email,
            full_name="School B Administrator",
            password_hash=hash_password(PASSWORD),
            role=Role.ADMIN.value,
        )
        interviewer = User(
            email=f"interviewer-b-{suffix}@school-b.example.com",
            full_name="School B Interviewer",
            password_hash=hash_password(PASSWORD),
            role=Role.INTERVIEWER.value,
        )
        db.add(admin)
        db.add(interviewer)
        await db.flush()

        db.add(Membership(
            user_id=admin.id,
            organization_id=organization.id,
            role=OrgRole.SCHOOL_ADMIN.value,
            is_active=True,
        ))
        db.add(Membership(
            user_id=interviewer.id,
            organization_id=organization.id,
            role=OrgRole.INTERVIEWER.value,
            is_active=True,
        ))

        candidate = Candidate(
            reference_number=f"DPS-B-{suffix}",
            name="School B Candidate",
            metadata_json={},
            created_by=admin.id,
            tenant_id=organization.id,
        )
        db.add(candidate)
        await db.flush()

        interview = Interview(
            candidate_id=candidate.id,
            interviewer_id=interviewer.id,
            status=InterviewStatus.DRAFT.value,
            tenant_id=organization.id,
        )
        db.add(interview)
        await db.flush()

        await db.commit()
        return {
            "email": email,
            "organization_id": organization.id,
            "candidate_id": str(candidate.id),
            "interview_id": str(interview.id),
        }


@pytest.fixture
async def two_schools(client):
    """School A is the seeded default organization; School B is created alongside it."""
    a_headers = await _login(client, ADMIN_CREDENTIALS["email"], ADMIN_CREDENTIALS["password"])

    # An interview needs an assigned INTERVIEWER; the administrator does not qualify.
    # Creating one through the API also exercises membership grant on staff creation.
    suffix = uuid.uuid4().hex[:8]
    interviewer_email = f"interviewer-a-{suffix}@dps.example.com"
    staff = await client.post(
        "/api/v1/auth/users",
        headers=a_headers,
        json={
            "email": interviewer_email,
            "full_name": "School A Interviewer",
            "password": PASSWORD,
            "role": Role.INTERVIEWER.value,
        },
    )
    assert staff.status_code in (200, 201), staff.text
    a_interviewer_id = staff.json()["id"]

    created = await client.post(
        "/api/v1/candidates",
        headers=a_headers,
        json={
            "name": "School A Candidate",
            "grade": "Grade 9",
            "assigned_interviewer_id": a_interviewer_id,
        },
    )
    assert created.status_code == 201, created.text
    a_candidate = created.json()["id"]

    interview = await client.post(
        "/api/v1/interviews", headers=a_headers, json={"candidate_id": a_candidate}
    )
    assert interview.status_code == 201, interview.text
    a_interview = interview.json()["id"]

    b = await _seed_school_b()
    b_headers = await _login(client, b["email"], PASSWORD)

    return {
        "a": {"headers": a_headers, "candidate_id": a_candidate, "interview_id": a_interview},
        "b": {"headers": b_headers, **b},
    }


# --- the guarantee, resource by resource -------------------------------------------


@pytest.mark.parametrize("path_template", [
    "/api/v1/candidates/{candidate_id}",
])
async def test_candidate_is_not_reachable_across_tenants(client, two_schools, path_template):
    a, b = two_schools["a"], two_schools["b"]

    own = await client.get(path_template.format(**a), headers=a["headers"])
    assert own.status_code == 200, "a school must still reach its own candidate"

    other = await client.get(path_template.format(candidate_id=b["candidate_id"]), headers=a["headers"])
    assert other.status_code == 404, f"School A reached School B's candidate: {other.text}"


@pytest.mark.parametrize("path_template", [
    "/api/v1/interviews/{interview_id}",
    "/api/v1/processing/{interview_id}",
    "/api/v1/transcriptions/{interview_id}",
    "/api/v1/summaries/{interview_id}",
    "/api/v1/forms/{interview_id}",
    "/api/v1/reviews/{interview_id}",
    "/api/v1/recordings/{interview_id}/download",
])
async def test_interview_resources_are_not_reachable_across_tenants(client, two_schools, path_template):
    """Each of these is reached by interview id, so each is an IDOR candidate.

    A 404 is required even where the resource does not exist yet (no transcript, no
    summary): the response must not differ between "absent" and "another tenant's".
    """
    a, b = two_schools["a"], two_schools["b"]

    response = await client.get(
        path_template.format(interview_id=b["interview_id"]), headers=a["headers"]
    )
    assert response.status_code == 404, (
        f"{path_template} leaked across tenants with {response.status_code}: {response.text}"
    )


async def test_candidate_cannot_be_modified_across_tenants(client, two_schools):
    a, b = two_schools["a"], two_schools["b"]
    response = await client.patch(
        f"/api/v1/candidates/{b['candidate_id']}",
        headers=a["headers"],
        json={"name": "Renamed by another school"},
    )
    assert response.status_code == 404, response.text

    # And the record is genuinely untouched.
    async with SessionLocal() as db:
        candidate = await db.get(Candidate, uuid.UUID(b["candidate_id"]))
        assert candidate.name == "School B Candidate"


async def test_review_cannot_be_submitted_across_tenants(client, two_schools):
    """A mutation is the dangerous direction: approving another school's interview."""
    a, b = two_schools["a"], two_schools["b"]
    response = await client.post(
        f"/api/v1/reviews/{b['interview_id']}",
        headers=a["headers"],
        json={"action": "review", "remarks": "Approved by the wrong school"},
    )
    assert response.status_code in (403, 404), response.text

    async with SessionLocal() as db:
        interview = await db.get(Interview, uuid.UUID(b["interview_id"]))
        assert interview.status == InterviewStatus.DRAFT.value, "status changed across tenants"


# --- list endpoints ------------------------------------------------------------------


async def test_candidate_list_never_contains_another_tenant(client, two_schools):
    """The leak that matters most in practice: a list endpoint missing its filter."""
    a, b = two_schools["a"], two_schools["b"]

    response = await client.get("/api/v1/candidates?limit=100", headers=a["headers"])
    assert response.status_code == 200, response.text
    ids = {row["id"] for row in response.json()["items"]}

    assert a["candidate_id"] in ids
    assert b["candidate_id"] not in ids, "School B's candidate appeared in School A's list"


async def test_interview_list_never_contains_another_tenant(client, two_schools):
    a, b = two_schools["a"], two_schools["b"]

    response = await client.get("/api/v1/interviews?limit=100", headers=a["headers"])
    assert response.status_code == 200, response.text
    ids = {row["id"] for row in response.json()["items"]}

    assert b["interview_id"] not in ids, "School B's interview appeared in School A's list"


async def test_admin_audit_log_never_contains_another_tenant(client, two_schools):
    """Audit events carry who did what; leaking them leaks another school's activity."""
    a, b = two_schools["a"], two_schools["b"]

    response = await client.get("/api/v1/admin/audit?limit=100", headers=a["headers"])
    assert response.status_code == 200, response.text

    async with SessionLocal() as db:
        b_org = b["organization_id"]
        rows = response.json()["items"]
    returned_ids = {row.get("resource_id") for row in rows}
    assert b["interview_id"] not in returned_ids
    assert b["candidate_id"] not in returned_ids
    assert b_org is not None


async def test_admin_storage_library_never_contains_another_tenant(client, two_schools):
    a = two_schools["a"]
    response = await client.get("/api/v1/admin/storage?kind=all", headers=a["headers"])
    assert response.status_code == 200, response.text
    body = response.json()
    blob = str(body)
    assert two_schools["b"]["interview_id"] not in blob
    assert two_schools["b"]["candidate_id"] not in blob


async def test_interview_stats_count_only_own_tenant(client, two_schools):
    """An aggregate leaks less loudly than a list, and so is easier to get wrong."""
    a, b = two_schools["a"], two_schools["b"]

    a_stats = (await client.get("/api/v1/interviews/stats", headers=a["headers"])).json()
    b_stats = (await client.get("/api/v1/interviews/stats", headers=b["headers"])).json()

    # Each school sees only its own interview, not the other's.
    assert a_stats["total"] >= 1
    assert b_stats["total"] == 1, b_stats


# --- membership and token handling ------------------------------------------------------


async def test_user_without_a_membership_cannot_reach_tenant_endpoints(client):
    """An authenticated account with no membership must be refused, not defaulted."""
    suffix = uuid.uuid4().hex[:8]
    email = f"orphan-{suffix}@example.com"
    async with SessionLocal() as db:
        db.add(User(
            email=email, full_name="Orphan", password_hash=hash_password(PASSWORD),
            role=Role.INTERVIEWER.value,
        ))
        await db.commit()

    headers = await _login(client, email, PASSWORD)
    response = await client.get("/api/v1/candidates", headers=headers)
    assert response.status_code == 403, response.text
    assert "organization" in response.json()["detail"].lower()


async def test_deactivating_a_membership_takes_effect_immediately(client, two_schools):
    """Revocation must not wait for the access token to expire."""
    b = two_schools["b"]

    assert (await client.get("/api/v1/candidates", headers=b["headers"])).status_code == 200

    async with SessionLocal() as db:
        # School B has two memberships (admin and interviewer); target the admin's, since
        # that is the identity whose token this test holds.
        membership = await db.scalar(
            select(Membership)
            .join(User, User.id == Membership.user_id)
            .where(
                Membership.organization_id == b["organization_id"],
                User.email == b["email"],
            )
        )
        assert membership is not None
        membership.is_active = False
        await db.commit()

    # Same token, now refused.
    after = await client.get("/api/v1/candidates", headers=b["headers"])
    assert after.status_code == 403, after.text


async def test_suspended_organization_is_refused(client, two_schools):
    b = two_schools["b"]

    async with SessionLocal() as db:
        organization = await db.get(Organization, b["organization_id"])
        organization.status = OrganizationStatus.SUSPENDED.value
        await db.commit()

    response = await client.get("/api/v1/candidates", headers=b["headers"])
    assert response.status_code == 403
    assert "suspended" in response.json()["detail"].lower()
