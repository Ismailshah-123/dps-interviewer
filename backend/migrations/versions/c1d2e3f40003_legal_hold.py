"""retention: legal hold on interviews

Spec section 9 requires a legal hold mechanism. An interview under hold is exempt from
retention deletion whatever the window says, so a shortened retention policy can never
destroy records that are under dispute or subject to a preservation obligation.

Additive, nullable-safe and reversible: existing interviews default to legal_hold false,
which is the behaviour they have today.

Revision ID: c1d2e3f40003
Revises: c1d2e3f40002
"""
import sqlalchemy as sa
from alembic import op

revision = "c1d2e3f40003"
down_revision = "c1d2e3f40002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("interviews") as batch:
        batch.add_column(sa.Column("legal_hold", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch.add_column(sa.Column("legal_hold_reason", sa.Text(), nullable=True))
    op.create_index("ix_interviews_legal_hold", "interviews", ["legal_hold"])


def downgrade() -> None:
    op.drop_index("ix_interviews_legal_hold", table_name="interviews")
    with op.batch_alter_table("interviews") as batch:
        batch.drop_column("legal_hold_reason")
        batch.drop_column("legal_hold")
