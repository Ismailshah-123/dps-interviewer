"""Migration tests for multi-tenancy phases 1 and 2.

Migrations are the highest-risk code in the repository: they run once, against real
institutional data, and a mistake is expensive to undo. These tests drive Alembic against
a throwaway SQLite database, seed rows through the real ORM models, and assert the
outcome, so the backfill is proven rather than assumed.

Seeding goes through SQLAlchemy deliberately. Hand-written SQL with dashed UUID strings
does not match how sa.Uuid() stores values on SQLite (CHAR(32), no dashes), so a
hand-seeded fixture produces joins that fail for reasons the migration is not responsible
for.
"""

import uuid

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, func, select, text

from app.models.models import (
    AuditEvent,
    Candidate,
    Interview,
    InterviewStatus,
    Membership,
    Organization,
    Recording,
    Role,
    School,
    Subscription,
    User,
)

PHASE_1 = "c1d2e3f40001"
PHASE_2 = "c1d2e3f40002"

BACKFILLED_TABLES = (
    "candidates",
    "interviews",
    "consent_records",
    "recordings",
    "stored_documents",
    "processing_jobs",
    "transcripts",
    "transcript_segments",
    "summaries",
    "interview_forms",
    "interview_form_field_values",
    "interview_reviews",
    "audit_events",
)


def _alembic_config(db_path):
    """Point Alembic at a throwaway database.

    env.py honours an explicitly set sqlalchemy.url over the cached application settings,
    which is what makes these tests possible. It builds an ASYNC engine, so the URL must
    name an async driver; the ORM seeding below uses the sync driver on the same file.
    """
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", f"sqlite+aiosqlite:///{db_path}")
    return cfg


@pytest.fixture
def migrated_db(tmp_path):
    """A database at phase 1, ready to be seeded and then backfilled."""
    db_path = tmp_path / "migration-test.db"
    cfg = _alembic_config(db_path)
    command.upgrade(cfg, PHASE_1)
    return db_path, cfg


def _seed(db_path):
    """Seed pre-tenancy rows through the ORM, as the running application would."""
    engine = create_engine(f"sqlite:///{db_path}")
    from sqlalchemy.orm import Session

    seeded = {}
    with Session(engine) as session:
        users = {}
        for email, role in [
            ("admin@dps.example.com", Role.ADMIN.value),
            ("principal@dps.example.com", Role.PRINCIPAL.value),
            ("interviewer@dps.example.com", Role.INTERVIEWER.value),
            ("reviewer@dps.example.com", Role.REVIEWER.value),
        ]:
            user = User(email=email, full_name=email, password_hash="x", role=role)
            session.add(user)
            users[role] = user
        session.flush()

        for n in range(5):
            candidate = Candidate(
                reference_number=f"DPS-SEED-{n}", name=f"Candidate {n}",
                metadata_json={}, created_by=users[Role.ADMIN.value].id,
            )
            session.add(candidate)
            session.flush()
            interview = Interview(
                candidate_id=candidate.id,
                interviewer_id=users[Role.INTERVIEWER.value].id,
                status=InterviewStatus.DRAFT.value,
            )
            session.add(interview)
            session.flush()
            session.add(Recording(
                interview_id=interview.id, storage_key=f"seed/{n}.webm",
                original_filename=f"{n}.webm", mime_type="audio/webm", size_bytes=10,
                sha256="a" * 64, created_by=users[Role.INTERVIEWER.value].id,
            ))
            session.add(AuditEvent(
                action="interview.created", resource_type="interview",
                resource_id=str(interview.id), metadata_json={},
            ))
        session.commit()
        seeded["users"] = {r: u.id for r, u in users.items()}
    engine.dispose()
    return seeded


def test_phase_1_leaves_existing_rows_untouched(migrated_db):
    """Phase 1 is additive: existing rows get tenant_id NULL and nothing breaks."""
    db_path, _ = migrated_db
    _seed(db_path)
    engine = create_engine(f"sqlite:///{db_path}")
    with engine.connect() as conn:
        for table in ("candidates", "interviews", "recordings"):
            total = conn.execute(text(f"SELECT count(*) FROM {table}")).scalar()  # noqa: S608
            nulls = conn.execute(text(f"SELECT count(*) FROM {table} WHERE tenant_id IS NULL")).scalar()  # noqa: S608
            assert total == nulls == 5, f"{table}: expected 5 rows, all NULL"
    engine.dispose()


def test_backfill_attributes_every_row_to_one_organization(migrated_db):
    db_path, cfg = migrated_db
    _seed(db_path)
    command.upgrade(cfg, PHASE_2)

    engine = create_engine(f"sqlite:///{db_path}")
    with engine.connect() as conn:
        org_id = conn.execute(select(Organization.__table__.c.id)).scalar()
        assert org_id is not None

        for table in BACKFILLED_TABLES:
            nulls = conn.execute(
                text(f"SELECT count(*) FROM {table} WHERE tenant_id IS NULL")  # noqa: S608
            ).scalar()
            assert nulls == 0, f"{table} still has {nulls} rows with NULL tenant_id"

        # Every interview lands in the default branch.
        assert conn.execute(
            text("SELECT count(*) FROM interviews WHERE branch_id IS NULL")
        ).scalar() == 0
    engine.dispose()


def test_backfill_creates_the_organization_hierarchy(migrated_db):
    db_path, cfg = migrated_db
    command.upgrade(cfg, PHASE_2)

    engine = create_engine(f"sqlite:///{db_path}")
    with engine.connect() as conn:
        org = conn.execute(
            select(Organization.__table__.c.id, Organization.__table__.c.slug,
                   Organization.__table__.c.status)
        ).one()
        assert org.slug == "dps"
        assert org.status == "active"

        school = conn.execute(
            select(School.__table__.c.id, School.__table__.c.organization_id)
        ).one()
        assert school.organization_id == org.id

        branch = conn.execute(text("SELECT name, school_id FROM branches")).one()
        assert branch.name == "Main"

        sub = conn.execute(
            select(Subscription.__table__.c.organization_id, Subscription.__table__.c.status)
        ).one()
        assert sub.organization_id == org.id
    engine.dispose()


def test_backfill_maps_legacy_roles_to_memberships(migrated_db):
    """Each existing user gets exactly one Membership with the mapped role.

    administrator maps to school_admin, NOT super_admin: super_admin is platform-level
    authority over every organization, so promoting an existing school administrator to
    it would widen their access beyond what they hold today.
    """
    db_path, cfg = migrated_db
    _seed(db_path)
    command.upgrade(cfg, PHASE_2)

    engine = create_engine(f"sqlite:///{db_path}")
    with engine.connect() as conn:
        rows = conn.execute(
            select(User.__table__.c.email, Membership.__table__.c.role)
            .select_from(
                Membership.__table__.join(
                    User.__table__, User.__table__.c.id == Membership.__table__.c.user_id
                )
            )
        ).fetchall()
        mapping = {email: role for email, role in rows}

        assert mapping == {
            "admin@dps.example.com": "school_admin",
            "principal@dps.example.com": "principal",
            "interviewer@dps.example.com": "interviewer",
            "reviewer@dps.example.com": "reviewer",
        }
        assert "super_admin" not in mapping.values()
    engine.dispose()


def test_backfill_leaves_shared_templates_unattributed(migrated_db):
    """tenant_id NULL on a template means platform-provided and readable by all.

    Attributing the seeded default template to the first organization would hide it from
    every organization onboarded later.
    """
    db_path, cfg = migrated_db
    engine = create_engine(f"sqlite:///{db_path}")
    from sqlalchemy.orm import Session

    from app.models.models import InterviewTemplate

    with Session(engine) as session:
        session.add(InterviewTemplate(name="Platform Default", active=True))
        session.commit()
    engine.dispose()

    command.upgrade(cfg, PHASE_2)

    engine = create_engine(f"sqlite:///{db_path}")
    with engine.connect() as conn:
        attributed = conn.execute(
            text("SELECT count(*) FROM interview_templates WHERE tenant_id IS NOT NULL")
        ).scalar()
        assert attributed == 0, "shared default templates must keep tenant_id NULL"
    engine.dispose()


def test_backfill_is_idempotent(migrated_db):
    """A resumed or repeated run must not duplicate organizations or memberships."""
    db_path, cfg = migrated_db
    _seed(db_path)
    command.upgrade(cfg, PHASE_2)
    command.downgrade(cfg, PHASE_1)
    command.upgrade(cfg, PHASE_2)

    engine = create_engine(f"sqlite:///{db_path}")
    with engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(Organization.__table__)).scalar() == 1
        assert conn.execute(select(func.count()).select_from(School.__table__)).scalar() == 1
        assert conn.execute(text("SELECT count(*) FROM branches")).scalar() == 1
        assert conn.execute(select(func.count()).select_from(Subscription.__table__)).scalar() == 1
        # One membership per seeded user, not two.
        assert conn.execute(select(func.count()).select_from(Membership.__table__)).scalar() == 4
    engine.dispose()


def test_backfill_downgrade_restores_pre_tenancy_state(migrated_db):
    db_path, cfg = migrated_db
    seeded = _seed(db_path)
    command.upgrade(cfg, PHASE_2)
    command.downgrade(cfg, PHASE_1)

    engine = create_engine(f"sqlite:///{db_path}")
    with engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(Organization.__table__)).scalar() == 0
        assert conn.execute(select(func.count()).select_from(Membership.__table__)).scalar() == 0
        for table in ("candidates", "interviews", "recordings"):
            nulls = conn.execute(
                text(f"SELECT count(*) FROM {table} WHERE tenant_id IS NULL")  # noqa: S608
            ).scalar()
            assert nulls == 5, f"{table}: tenant_id should be cleared on downgrade"
        # The institutional data itself survives the downgrade untouched.
        assert conn.execute(select(func.count()).select_from(User.__table__)).scalar() == len(seeded["users"])
        assert conn.execute(text("SELECT count(*) FROM candidates")).scalar() == 5
    engine.dispose()


def test_backfill_on_an_empty_database_still_creates_the_organization(migrated_db):
    """A fresh deployment must land in the same shape as a migrated one."""
    _, cfg = migrated_db
    command.upgrade(cfg, PHASE_2)

    db_path, _ = migrated_db
    engine = create_engine(f"sqlite:///{db_path}")
    with engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(Organization.__table__)).scalar() == 1
        assert conn.execute(select(func.count()).select_from(Membership.__table__)).scalar() == 0
    engine.dispose()


def test_uuid_round_trips_through_the_backfill(migrated_db):
    """Guards the defect found while building this: raw sa.text() gives SQLAlchemy no type
    information, so a Python UUID fails to bind on SQLite while working on PostgreSQL.
    The migration uses typed sa.table() columns so one file serves both dialects.
    """
    db_path, cfg = migrated_db
    _seed(db_path)
    command.upgrade(cfg, PHASE_2)

    engine = create_engine(f"sqlite:///{db_path}")
    with engine.connect() as conn:
        tenant_ids = conn.execute(select(Candidate.__table__.c.tenant_id)).scalars().all()
        org_id = conn.execute(select(Organization.__table__.c.id)).scalar()
        assert tenant_ids, "no candidates were backfilled"
        assert all(isinstance(t, uuid.UUID) for t in tenant_ids), "tenant_id did not round-trip as UUID"
        assert set(tenant_ids) == {org_id}
    engine.dispose()
