"""Retention purge regression tests.

Guards the bug where purge_old_recordings constructed LocalPrivateStorage() directly,
ignoring STORAGE_PROVIDER. Under STORAGE_PROVIDER=r2 that deleted the database rows
while the audio stayed in the bucket, and reported success.
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.core.config import settings
from app.services import retention


class FakeStorage:
    """Records what the purge asked of storage."""

    def __init__(self, *, present=True, fail_on_delete=False, survives_delete=False):
        self._present = dict.fromkeys(present if isinstance(present, list) else [], True)
        self._default_present = present if isinstance(present, bool) else True
        self.fail_on_delete = fail_on_delete
        self.survives_delete = survives_delete
        self.deleted: list[str] = []
        self._gone: set[str] = set()

    def exists(self, key):
        if key in self._gone:
            return False
        return self._default_present

    def delete(self, key):
        self.deleted.append(key)
        if self.fail_on_delete:
            raise RuntimeError("storage unavailable")
        if not self.survives_delete:
            self._gone.add(key)


class FakeRecording:
    def __init__(self, key="tenant/a/rec.webm", age_days=400):
        self.id = uuid4()
        self.interview_id = uuid4()
        self.storage_key = key
        self.created_at = datetime.now(UTC) - timedelta(days=age_days)


class FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class FakeSession:
    def __init__(self, rows):
        self._rows = rows
        self.deleted_rows = []
        self.added = []
        self.committed = False

    async def scalars(self, _stmt):
        return FakeResult(self._rows)

    async def delete(self, row):
        self.deleted_rows.append(row)

    def add(self, obj):
        self.added.append(obj)

    async def commit(self):
        self.committed = True

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def _install(monkeypatch, rows, storage):
    session = FakeSession(rows)
    monkeypatch.setattr(retention, "SessionLocal", lambda: session)
    monkeypatch.setattr(retention, "get_storage", lambda: storage)
    return session


async def test_purge_uses_the_configured_storage_provider(monkeypatch):
    """The regression: the purge must go through get_storage(), not local disk."""
    monkeypatch.setattr(settings, "storage_provider", "r2")
    rec = FakeRecording()
    storage = FakeStorage()
    session = _install(monkeypatch, [rec], storage)

    result = await retention.purge_old_recordings(dry_run=False)

    assert storage.deleted == [rec.storage_key], "object was not deleted from configured storage"
    assert session.deleted_rows == [rec]
    assert result["deleted"] == 1
    assert result["failed"] == []
    assert result["storage_provider"] == "r2"


async def test_dry_run_deletes_nothing(monkeypatch):
    rec = FakeRecording()
    storage = FakeStorage()
    session = _install(monkeypatch, [rec], storage)

    result = await retention.purge_old_recordings(dry_run=True)

    assert storage.deleted == []
    assert session.deleted_rows == []
    assert session.committed is False
    assert result["candidates"] == 1
    assert result["deleted"] == 0


async def test_row_survives_when_object_deletion_fails(monkeypatch):
    """A storage outage must not orphan audio by dropping its only database record."""
    rec = FakeRecording()
    storage = FakeStorage(fail_on_delete=True)
    session = _install(monkeypatch, [rec], storage)

    result = await retention.purge_old_recordings(dry_run=False)

    assert session.deleted_rows == [], "row was removed even though the object is still stored"
    assert result["deleted"] == 0
    assert len(result["failed"]) == 1
    assert result["failed"][0]["stage"] == "delete"


async def test_row_survives_when_object_still_present_after_delete(monkeypatch):
    """Deletion is verified, not assumed."""
    rec = FakeRecording()
    storage = FakeStorage(survives_delete=True)
    session = _install(monkeypatch, [rec], storage)

    result = await retention.purge_old_recordings(dry_run=False)

    assert session.deleted_rows == []
    assert result["deleted"] == 0
    assert result["failed"][0]["stage"] == "verify"


async def test_deletion_is_audited(monkeypatch):
    rec = FakeRecording()
    storage = FakeStorage()
    session = _install(monkeypatch, [rec], storage)

    await retention.purge_old_recordings(dry_run=False)

    actions = [getattr(obj, "action", None) for obj in session.added]
    assert "recording.retention_deleted" in actions, "retention deletion was not audited"


@pytest.mark.parametrize("provider", ["local", "r2"])
async def test_report_names_the_provider_it_used(monkeypatch, provider):
    monkeypatch.setattr(settings, "storage_provider", provider)
    session = _install(monkeypatch, [], FakeStorage())
    assert session is not None
    result = await retention.purge_old_recordings(dry_run=True)
    assert result["storage_provider"] == provider
