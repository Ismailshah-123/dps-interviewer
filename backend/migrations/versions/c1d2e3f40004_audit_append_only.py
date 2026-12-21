"""audit: make audit_events append-only at the database level

Audit finding SEC-3 / spec section 20: "Normal users must not be able to edit audit
records." The table and helper were sound, but nothing stopped any code holding a session
from updating or deleting a row -- including a bug, a careless migration, or an attacker
who reached the database. An audit log that the application can rewrite is not evidence.

Enforced with triggers rather than only in application code, because the guarantee has to
hold for every path to the database, not just the ones that go through our ORM.

PostgreSQL and SQLite are both handled; the tests run on SQLite and production is
PostgreSQL, so enforcing on only one would leave the guarantee untested or unapplied.

Deliberately NOT blocked: INSERT, and deletion of the whole table by a migration. Audit
retention is a legitimate operation; it just must not be reachable from ordinary code.

Revision ID: c1d2e3f40004
Revises: c1d2e3f40003
"""
from alembic import op

revision = "c1d2e3f40004"
down_revision = "c1d2e3f40003"
branch_labels = None
depends_on = None

# One statement per execute. asyncpg PREPARES every statement, and a prepared statement
# cannot contain multiple commands -- a combined CREATE FUNCTION + CREATE TRIGGER block
# fails with "cannot insert multiple commands into a prepared statement". SQLite accepted
# the combined form, so this only surfaced when the migration was first run against real
# PostgreSQL.
POSTGRES_UP = [
    """
    CREATE OR REPLACE FUNCTION dps_audit_events_immutable() RETURNS trigger AS $$
    BEGIN
        RAISE EXCEPTION 'audit_events is append-only: % is not permitted', TG_OP
            USING ERRCODE = 'restrict_violation';
    END;
    $$ LANGUAGE plpgsql;
    """,
    """
    CREATE TRIGGER audit_events_no_update
        BEFORE UPDATE ON audit_events
        FOR EACH ROW EXECUTE FUNCTION dps_audit_events_immutable();
    """,
    """
    CREATE TRIGGER audit_events_no_delete
        BEFORE DELETE ON audit_events
        FOR EACH ROW EXECUTE FUNCTION dps_audit_events_immutable();
    """,
]

POSTGRES_DOWN = [
    "DROP TRIGGER IF EXISTS audit_events_no_update ON audit_events;",
    "DROP TRIGGER IF EXISTS audit_events_no_delete ON audit_events;",
    "DROP FUNCTION IF EXISTS dps_audit_events_immutable();",
]

SQLITE_UP = [
    """
    CREATE TRIGGER audit_events_no_update
    BEFORE UPDATE ON audit_events
    BEGIN
        SELECT RAISE(ABORT, 'audit_events is append-only: UPDATE is not permitted');
    END;
    """,
    """
    CREATE TRIGGER audit_events_no_delete
    BEFORE DELETE ON audit_events
    BEGIN
        SELECT RAISE(ABORT, 'audit_events is append-only: DELETE is not permitted');
    END;
    """,
]

SQLITE_DOWN = [
    "DROP TRIGGER IF EXISTS audit_events_no_update;",
    "DROP TRIGGER IF EXISTS audit_events_no_delete;",
]


def upgrade() -> None:
    dialect = op.get_bind().dialect.name
    statements = POSTGRES_UP if dialect == "postgresql" else SQLITE_UP if dialect == "sqlite" else []
    for statement in statements:
        op.execute(statement)
    # Any other dialect is left unprotected rather than silently half-protected; the
    # application-level guard in services/audit.py still applies.


def downgrade() -> None:
    dialect = op.get_bind().dialect.name
    statements = POSTGRES_DOWN if dialect == "postgresql" else SQLITE_DOWN if dialect == "sqlite" else []
    for statement in statements:
        op.execute(statement)
