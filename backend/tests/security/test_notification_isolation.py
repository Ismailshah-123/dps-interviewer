"""A notification inbox belongs to one person (spec section 14).

The tenant guard proves the queries carry a user predicate. These tests prove the
behaviour over HTTP: that one member of staff cannot read, count or clear another's
notifications, even inside the same school where tenant scoping would let them through.
"""

import uuid

import pytest

from app.db.session import SessionLocal
from app.models.models import Notification, NotificationEvent
from tests.conftest import ADMIN_CREDENTIALS


async def _login(client, email: str, password: str) -> dict[str, str]:
    r = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _staff(client, admin_headers) -> tuple[str, str, dict[str, str]]:
    email = f"staff-{uuid.uuid4().hex[:8]}@dps.edu.pk"
    password = "StaffPassword123!"
    r = await client.post(
        "/api/v1/auth/users",
        headers=admin_headers,
        json={
            "email": email,
            "full_name": "Staff Member",
            "password": password,
            "role": "interviewer",
        },
    )
    assert r.status_code in (200, 201), r.text
    return r.json()["id"], email, await _login(client, email, password)


@pytest.fixture
async def two_staff(client):
    admin_headers = await _login(client, **ADMIN_CREDENTIALS)
    a_id, _, a_headers = await _staff(client, admin_headers)
    b_id, _, b_headers = await _staff(client, admin_headers)
    return (a_id, a_headers), (b_id, b_headers), admin_headers


async def _give(user_id: str, title: str) -> str:
    """Put a notification directly in someone's inbox."""
    async with SessionLocal() as db:
        row = Notification(
            user_id=uuid.UUID(user_id),
            event=NotificationEvent.REPORT_READY.value,
            channel="in_app",
            status="delivered",
            title=title,
            body="body",
            attempts=1,
        )
        db.add(row)
        await db.commit()
        return str(row.id)


async def test_inbox_contains_only_the_callers_notifications(client, two_staff):
    (a_id, a_headers), (b_id, b_headers), _ = two_staff
    await _give(a_id, "For A only")
    await _give(b_id, "For B only")

    a_titles = [n["title"] for n in (await client.get("/api/v1/notifications", headers=a_headers)).json()["items"]]
    b_titles = [n["title"] for n in (await client.get("/api/v1/notifications", headers=b_headers)).json()["items"]]

    assert "For A only" in a_titles
    assert "For B only" not in a_titles
    assert "For B only" in b_titles
    assert "For A only" not in b_titles


async def test_unread_count_does_not_leak_across_users(client, two_staff):
    (a_id, a_headers), (b_id, b_headers), _ = two_staff
    for i in range(3):
        await _give(a_id, f"A {i}")
    await _give(b_id, "B 0")

    assert (await client.get("/api/v1/notifications/unread-count", headers=a_headers)).json()["unread"] == 3
    assert (await client.get("/api/v1/notifications/unread-count", headers=b_headers)).json()["unread"] == 1


async def test_marking_another_users_notification_read_does_nothing(client, two_staff):
    """The dangerous case: mark-read takes ids from the request body.

    Without the user predicate a caller could clear somebody else's inbox -- destructive,
    silent, and invisible to the victim. The response must also not reveal that the id
    exists, so this is a no-op rather than a 404.
    """
    (_a_id, a_headers), (b_id, b_headers), _ = two_staff
    b_notification = await _give(b_id, "B private")

    r = await client.post("/api/v1/notifications/read", headers=a_headers, json={"ids": [b_notification]})
    assert r.status_code == 200, r.text
    assert r.json()["marked"] == 0

    # B's notification is still unread.
    b_items = (await client.get("/api/v1/notifications", headers=b_headers)).json()["items"]
    assert any(n["id"] == b_notification and n["read_at"] is None for n in b_items)


async def test_mark_all_read_stops_at_the_callers_own_rows(client, two_staff):
    """An empty id list means "all mine", never "all"."""
    (a_id, a_headers), (b_id, b_headers), _ = two_staff
    await _give(a_id, "A one")
    await _give(b_id, "B one")

    r = await client.post("/api/v1/notifications/read", headers=a_headers, json={"ids": []})
    assert r.status_code == 200
    assert (await client.get("/api/v1/notifications/unread-count", headers=b_headers)).json()["unread"] == 1


async def test_inbox_requires_authentication(client):
    assert (await client.get("/api/v1/notifications")).status_code in (401, 403)


async def test_account_security_preference_cannot_be_switched_off(client, two_staff):
    (_a_id, a_headers), _b, _admin = two_staff
    r = await client.put(
        "/api/v1/notifications/preferences",
        headers=a_headers,
        json={"event": NotificationEvent.ACCOUNT_SECURITY.value, "channel": "in_app", "enabled": False},
    )
    assert r.status_code == 400
    assert "cannot be switched off" in r.text


async def test_preference_round_trip(client, two_staff):
    (_a_id, a_headers), _b, _admin = two_staff
    event = NotificationEvent.REPORT_READY.value

    before = (await client.get("/api/v1/notifications/preferences", headers=a_headers)).json()["items"]
    # Absence of a stored row must read as enabled.
    assert next(p for p in before if p["event"] == event)["enabled"] is True

    assert (await client.put(
        "/api/v1/notifications/preferences",
        headers=a_headers,
        json={"event": event, "channel": "in_app", "enabled": False},
    )).status_code == 200

    after = (await client.get("/api/v1/notifications/preferences", headers=a_headers)).json()["items"]
    assert next(p for p in after if p["event"] == event)["enabled"] is False
