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


class _NotHeld:
    """Stand-in interview with no legal hold."""

    legal_hold = False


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

    async def get(self, _model, _pk):
        """The purge now looks up the parent interview to check legal hold.

        Returns a non-held interview by default; HoldAwareSession below overrides this
        to exercise the hold.
        """
        return _NotHeld()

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


# ---------------------------------------------------------------------------
# Legal hold, documents, transcripts and the scheduler (audit MISS-4, PART-3)
# ---------------------------------------------------------------------------


class FakeInterview:
    def __init__(self, legal_hold=False):
        self.id = uuid4()
        self.legal_hold = legal_hold


class HoldAwareSession(FakeSession):
    """A session whose get() returns a chosen interview, so legal hold can be exercised."""

    def __init__(self, rows, interview):
        super().__init__(rows)
        self._interview = interview

    async def get(self, _model, _pk):
        return self._interview


async def test_legal_hold_exempts_a_recording_from_deletion(monkeypatch):
    """Spec section 9: a hold must survive any retention window, however short."""
    rec = FakeRecording()
    storage = FakeStorage()
    session = HoldAwareSession([rec], FakeInterview(legal_hold=True))
    monkeypatch.setattr(retention, "SessionLocal", lambda: session)
    monkeypatch.setattr(retention, "get_storage", lambda: storage)

    result = await retention.purge_old_recordings(dry_run=False)

    assert storage.deleted == [], "a recording under legal hold was deleted"
    assert session.deleted_rows == []
    assert result["deleted"] == 0
    assert result["skipped_legal_hold"] == 1


async def test_recording_without_a_hold_is_still_deleted(monkeypatch):
    """The hold must be the exception, not a blanket stop."""
    rec = FakeRecording()
    storage = FakeStorage()
    session = HoldAwareSession([rec], FakeInterview(legal_hold=False))
    monkeypatch.setattr(retention, "SessionLocal", lambda: session)
    monkeypatch.setattr(retention, "get_storage", lambda: storage)

    result = await retention.purge_old_recordings(dry_run=False)

    assert storage.deleted == [rec.storage_key]
    assert result["deleted"] == 1
    assert result["skipped_legal_hold"] == 0


class FakeDocument:
    def __init__(self, key="tenant/a/report.pdf", age_days=400):
        from datetime import datetime, timedelta
        self.id = uuid4()
        self.interview_id = uuid4()
        self.storage_key = key
        self.document_type = "final_interview_pdf"
        self.created_at = datetime.now(UTC) - timedelta(days=age_days)


async def test_documents_are_purged(monkeypatch):
    """Audit PART-3: PDFs were retained forever because nothing purged them."""
    doc = FakeDocument()
    storage = FakeStorage()
    session = HoldAwareSession([doc], FakeInterview())
    monkeypatch.setattr(retention, "SessionLocal", lambda: session)
    monkeypatch.setattr(retention, "get_storage", lambda: storage)

    result = await retention.purge_old_documents(dry_run=False)

    assert storage.deleted == [doc.storage_key]
    assert session.deleted_rows == [doc]
    assert result["deleted"] == 1


async def test_documents_respect_legal_hold(monkeypatch):
    doc = FakeDocument()
    storage = FakeStorage()
    session = HoldAwareSession([doc], FakeInterview(legal_hold=True))
    monkeypatch.setattr(retention, "SessionLocal", lambda: session)
    monkeypatch.setattr(retention, "get_storage", lambda: storage)

    result = await retention.purge_old_documents(dry_run=False)

    assert storage.deleted == []
    assert result["skipped_legal_hold"] == 1


class FakeTranscript:
    def __init__(self, age_days=400):
        from datetime import datetime, timedelta
        self.id = uuid4()
        self.interview_id = uuid4()
        self.created_at = datetime.now(UTC) - timedelta(days=age_days)


async def test_transcripts_are_purged(monkeypatch):
    """A policy that deletes the audio and keeps a verbatim transcript forever has not
    retained anything; it has changed the medium."""
    transcript = FakeTranscript()
    session = HoldAwareSession([transcript], FakeInterview())
    monkeypatch.setattr(retention, "SessionLocal", lambda: session)
    monkeypatch.setattr(retention, "get_storage", lambda: FakeStorage())

    result = await retention.purge_old_transcripts(dry_run=False)

    assert session.deleted_rows == [transcript]
    assert result["deleted"] == 1


async def test_transcripts_respect_legal_hold(monkeypatch):
    transcript = FakeTranscript()
    session = HoldAwareSession([transcript], FakeInterview(legal_hold=True))
    monkeypatch.setattr(retention, "SessionLocal", lambda: session)
    monkeypatch.setattr(retention, "get_storage", lambda: FakeStorage())

    result = await retention.purge_old_transcripts(dry_run=False)

    assert session.deleted_rows == []
    assert result["skipped_legal_hold"] == 1


async def test_scheduler_is_disabled_by_default():
    """Switching on deletion of institutional records must be a deliberate act."""
    assert settings.retention_scheduler_enabled is False


async def test_scheduler_defaults_to_dry_run_while_disabled(monkeypatch):
    """With the scheduler off, a manual sweep must not delete anything."""
    from app.workers import retention_scheduler

    captured = {}

    async def fake_purge_all(dry_run=True, actor_user_id=None):
        captured["dry_run"] = dry_run
        return {k: {"deleted": 0} for k in ("recordings", "transcripts", "documents")}

    class LockSession:
        bind = None
        async def execute(self, *a, **k): return None
        async def __aenter__(self): return self
        async def __aexit__(self, *e): return False

    monkeypatch.setattr(settings, "retention_scheduler_enabled", False)
    monkeypatch.setattr(retention_scheduler, "SessionLocal", lambda: LockSession())
    monkeypatch.setattr(retention_scheduler, "purge_all", fake_purge_all)

    await retention_scheduler.run_retention_once()
    assert captured["dry_run"] is True, "a disabled scheduler must not delete"


async def test_scheduler_loop_returns_immediately_when_disabled(monkeypatch):
    import asyncio

    from app.workers import retention_scheduler

    monkeypatch.setattr(settings, "retention_scheduler_enabled", False)
    stop = asyncio.Event()
    # Must return rather than sleep for the interval.
    await asyncio.wait_for(retention_scheduler.retention_loop(stop), timeout=2)
