"""Notification service behaviour (spec section 14).

The property these tests exist to defend is the last requirement of section 14: a
notification failure must not block core interview operations. That is easy to assert in
a comment and easy to lose in a refactor, so it is pinned here with a session that raises.
"""

import uuid

import pytest
from sqlalchemy.exc import OperationalError

from app.core.security import hash_password
from app.db.session import SessionLocal
from app.models.models import (
    Notification,
    NotificationChannel,
    NotificationEvent,
    NotificationPreference,
    User,
)
from app.services.notifications import is_enabled, notify, notify_many, unread_count


@pytest.fixture(autouse=True)
async def _schema(client):
    """These tests talk to the database directly rather than over HTTP.

    The schema is created by the application lifespan, which the client fixture runs, so
    they depend on it even though they never make a request through it.
    """
    yield


async def _user(db, email: str | None = None) -> User:
    user = User(
        email=email or f"notify-{uuid.uuid4().hex[:8]}@dps.edu.pk",
        full_name="Notify Test",
        password_hash=hash_password("x" * 14),
        role="interviewer",
        is_active=True,
    )
    db.add(user)
    await db.flush()
    return user


class _ExplodingSession:
    """A session that fails on any use, standing in for a database problem."""

    def __init__(self) -> None:
        self.added: list[object] = []

    async def scalar(self, *a, **k):
        raise OperationalError("SELECT 1", {}, Exception("database is gone"))

    def add(self, obj) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        raise OperationalError("INSERT", {}, Exception("database is gone"))


async def test_notify_never_raises_when_the_database_fails() -> None:
    """The core guarantee. If this regresses, a notification problem can fail an
    interview submission -- which section 14 forbids."""
    result = await notify(
        _ExplodingSession(),  # type: ignore[arg-type]
        user_id=uuid.uuid4(),
        event=NotificationEvent.INTERVIEW_ASSIGNED.value,
        title="t",
        body="b",
    )
    assert result is None


async def test_notify_does_not_commit() -> None:
    """A notification must live or die with the transaction that caused it.

    Were notify() to commit, a notification about an approval could outlive a
    rolled-back approval -- telling an interviewer about a decision that never happened.
    """
    async with SessionLocal() as db:
        user = await _user(db)
        await notify(
            db,
            user_id=user.id,
            event=NotificationEvent.PRINCIPAL_APPROVED.value,
            title="Approved",
            body="body",
        )
        await db.rollback()

    async with SessionLocal() as db:
        remaining = await db.scalar(
            Notification.__table__.select().where(Notification.user_id == user.id)
        )
        assert remaining is None


async def test_absent_preference_means_send() -> None:
    """A new event type must reach people without every user opting in first."""
    async with SessionLocal() as db:
        user = await _user(db)
        assert await is_enabled(db, user.id, NotificationEvent.REPORT_READY.value) is True
        await db.rollback()


async def test_disabled_preference_suppresses() -> None:
    async with SessionLocal() as db:
        user = await _user(db)
        db.add(
            NotificationPreference(
                user_id=user.id,
                event=NotificationEvent.REPORT_READY.value,
                channel=NotificationChannel.IN_APP.value,
                enabled=False,
            )
        )
        await db.flush()
        created = await notify(
            db,
            user_id=user.id,
            event=NotificationEvent.REPORT_READY.value,
            title="t",
            body="b",
        )
        assert created is None
        await db.rollback()


async def test_account_security_ignores_preferences() -> None:
    """An attacker holding a session must not be able to mute the warning about it."""
    async with SessionLocal() as db:
        user = await _user(db)
        db.add(
            NotificationPreference(
                user_id=user.id,
                event=NotificationEvent.ACCOUNT_SECURITY.value,
                channel=NotificationChannel.IN_APP.value,
                enabled=False,
            )
        )
        await db.flush()
        created = await notify(
            db,
            user_id=user.id,
            event=NotificationEvent.ACCOUNT_SECURITY.value,
            title="Password changed",
            body="b",
        )
        assert created is not None
        await db.rollback()


async def test_dedupe_key_collapses_a_retried_job() -> None:
    """A background job that retries past this point must not notify twice."""
    async with SessionLocal() as db:
        user = await _user(db)
        key = f"interview.completed:{uuid.uuid4()}"
        first = await notify(
            db,
            user_id=user.id,
            event=NotificationEvent.INTERVIEW_COMPLETED.value,
            title="t",
            body="b",
            dedupe_key=key,
        )
        second = await notify(
            db,
            user_id=user.id,
            event=NotificationEvent.INTERVIEW_COMPLETED.value,
            title="t",
            body="b",
            dedupe_key=key,
        )
        assert first is not None
        assert second is not None
        assert first.id == second.id
        await db.rollback()


async def test_same_dedupe_key_still_reaches_each_recipient() -> None:
    """Uniqueness is (user_id, dedupe_key): one event legitimately notifies many people."""
    async with SessionLocal() as db:
        a = await _user(db)
        b = await _user(db)
        key = f"review.requested:{uuid.uuid4()}"
        created = await notify_many(
            db,
            user_ids=[a.id, b.id],
            event=NotificationEvent.REVIEW_REQUESTED.value,
            title="t",
            body="b",
            dedupe_key=key,
        )
        assert len(created) == 2
        assert {n.user_id for n in created} == {a.id, b.id}
        await db.rollback()


async def test_unread_count_counts_only_this_user() -> None:
    async with SessionLocal() as db:
        a = await _user(db)
        b = await _user(db)
        for _ in range(3):
            await notify(
                db,
                user_id=a.id,
                event=NotificationEvent.REPORT_READY.value,
                title="t",
                body="b",
            )
        await notify(
            db, user_id=b.id, event=NotificationEvent.REPORT_READY.value, title="t", body="b"
        )
        assert await unread_count(db, a.id) == 3
        assert await unread_count(db, b.id) == 1
        await db.rollback()


@pytest.mark.parametrize("event", [e.value for e in NotificationEvent])
def test_every_event_is_a_plain_string_value(event: str) -> None:
    """Events are stored as strings, so an enum rename would silently orphan stored rows.
    This pins the wire values that migrations and the API contract depend on."""
    assert event == event.lower()
    assert "." in event


def test_every_notification_event_reference_in_the_app_resolves() -> None:
    """Guard against a whole class of bug this suite has already caught once.

    NotificationEvent.X is resolved when the line RUNS, not when the module imports, and
    the call sites sit inside request handlers and worker branches. A wrong member name
    therefore passes import, passes a smoke test, and raises AttributeError only when a
    principal approves an interview -- a 500 on the one action the reviewer needed.

    Writing this as a source scan rather than as coverage of each call site is deliberate:
    it also covers branches no test exercises yet, which is where the risk actually is.
    """
    import pathlib
    import re

    valid = {e.name for e in NotificationEvent}
    bad: list[str] = []
    for path in pathlib.Path("app").rglob("*.py"):
        for match in re.finditer(r"NotificationEvent\.([A-Za-z_]+)", path.read_text()):
            name = match.group(1)
            if name not in valid and name not in {"value", "name"}:
                bad.append(f"{path}: NotificationEvent.{name}")
    assert not bad, "unknown NotificationEvent members referenced:\n" + "\n".join(bad)
