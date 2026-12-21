"""audit_events must be append-only (audit SEC-3, spec section 20).

"Normal users must not be able to edit audit records." The table and the helper were
already sound; nothing stopped code from rewriting a row. An audit log the application can
rewrite is not evidence, and approval decisions on candidate interviews are exactly the
records that must not be quietly editable.

Two layers, tested separately:
  - database triggers (migration c1d2e3f40004) -- the real guarantee, because they hold
    for every path to the database, not only the ones going through this ORM
  - a SQLAlchemy before_flush guard -- so the failure is a clear Python error at the point
    of the mistake, and so the rule still applies on a schema built by metadata.create_all
"""

import uuid

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session as SyncSession

from app.db.session import SessionLocal
from app.models.models import AuditEvent
from app.services.audit import AuditEventImmutable, record_audit


# --- layer 2: the ORM guard --------------------------------------------------------


async def test_an_audit_record_cannot_be_modified(client):
    """client is requested so the schema exists before this runs."""
    assert client is not None
    async with SessionLocal() as db:
        event = await record_audit(
            db, actor_user_id=None, action="test.created",
            resource_type="test", resource_id=str(uuid.uuid4()), commit=True,
        )
        event_id = event.id

    async with SessionLocal() as db:
        stored = await db.get(AuditEvent, event_id)
        stored.action = "test.tampered"
        with pytest.raises(AuditEventImmutable):
            await db.commit()

    # And the stored value is untouched.
    async with SessionLocal() as db:
        stored = await db.get(AuditEvent, event_id)
        assert stored.action == "test.created"


async def test_an_audit_record_cannot_be_deleted(client):
    assert client is not None
    async with SessionLocal() as db:
        event = await record_audit(
            db, actor_user_id=None, action="test.to_delete",
            resource_type="test", resource_id=str(uuid.uuid4()), commit=True,
        )
        event_id = event.id

    async with SessionLocal() as db:
        stored = await db.get(AuditEvent, event_id)
        await db.delete(stored)
        with pytest.raises(AuditEventImmutable):
            await db.commit()

    async with SessionLocal() as db:
        assert await db.get(AuditEvent, event_id) is not None


async def test_appending_is_still_allowed(client):
    """Append is the entire purpose of the table; the guard must not block it."""
    assert client is not None
    async with SessionLocal() as db:
        before = len((await db.scalars(select(AuditEvent))).all())
        await record_audit(
            db, actor_user_id=None, action="test.appended",
            resource_type="test", resource_id=str(uuid.uuid4()), commit=True,
        )
        after = len((await db.scalars(select(AuditEvent))).all())
    assert after == before + 1


async def test_other_models_are_unaffected(client, school_admin_headers):
    """The guard must be specific to AuditEvent, not a blanket block on updates."""
    created = await client.post(
        "/api/v1/candidates", headers=school_admin_headers,
        json={"name": "Editable Candidate"},
    )
    assert created.status_code == 201, created.text
    updated = await client.patch(
        f"/api/v1/candidates/{created.json()['id']}",
        headers=school_admin_headers, json={"name": "Renamed"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["name"] == "Renamed"


@pytest.fixture
async def school_admin_headers(client):
    from tests.conftest import ADMIN_CREDENTIALS

    r = await client.post("/api/v1/auth/login", json=ADMIN_CREDENTIALS)
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


# --- layer 1: the database triggers ---------------------------------------------------


@pytest.fixture
def migrated_db(tmp_path):
    """A database built by MIGRATIONS, so the triggers are present.

    The suite's own schema comes from metadata.create_all, which does not create triggers,
    so the database-level guarantee has to be tested against a migrated database or it is
    not tested at all.
    """
    db_path = tmp_path / "audit-triggers.db"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", f"sqlite+aiosqlite:///{db_path}")
    command.upgrade(cfg, "head")
    return db_path


def _insert_event(conn):
    event_id = uuid.uuid4()
    conn.execute(
        text(
            "INSERT INTO audit_events (id, action, resource_type, metadata_json, created_at) "
            "VALUES (:id, 'trigger.test', 'test', '{}', CURRENT_TIMESTAMP)"
        ),
        {"id": event_id.hex},
    )
    return event_id


def test_database_triggers_exist(migrated_db):
    engine = create_engine(f"sqlite:///{migrated_db}")
    with engine.connect() as conn:
        triggers = {
            row[0] for row in conn.execute(
                text("SELECT name FROM sqlite_master WHERE type = 'trigger'")
            )
        }
    engine.dispose()
    assert {"audit_events_no_update", "audit_events_no_delete"} <= triggers, triggers


def test_database_rejects_a_raw_update(migrated_db):
    """The guarantee that matters: it holds even for SQL that bypasses the ORM entirely."""
    engine = create_engine(f"sqlite:///{migrated_db}")
    with SyncSession(engine) as session:
        event_id = _insert_event(session)
        session.commit()

        with pytest.raises(Exception) as exc:
            session.execute(
                text("UPDATE audit_events SET action = 'tampered' WHERE id = :id"),
                {"id": event_id.hex},
            )
            session.commit()
        assert "append-only" in str(exc.value).lower()
    engine.dispose()


def test_database_rejects_a_raw_delete(migrated_db):
    engine = create_engine(f"sqlite:///{migrated_db}")
    with SyncSession(engine) as session:
        event_id = _insert_event(session)
        session.commit()

        with pytest.raises(Exception) as exc:
            session.execute(
                text("DELETE FROM audit_events WHERE id = :id"), {"id": event_id.hex}
            )
            session.commit()
        assert "append-only" in str(exc.value).lower()
    engine.dispose()


def test_database_still_accepts_an_insert(migrated_db):
    engine = create_engine(f"sqlite:///{migrated_db}")
    with SyncSession(engine) as session:
        _insert_event(session)
        session.commit()
        count = session.execute(text("SELECT count(*) FROM audit_events")).scalar()
    engine.dispose()
    assert count >= 1
