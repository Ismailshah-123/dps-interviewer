"""transcript quality warning

Additive and nullable, so it deploys without touching existing rows.

Revision ID: c1d2e3f40006
Revises: c1d2e3f40005
"""
import sqlalchemy as sa
from alembic import op

revision = "c1d2e3f40006"
down_revision = "c1d2e3f40005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Existing transcripts stay NULL: they were produced before the check existed, and
    # back-filling "no warning" would assert something that was never evaluated.
    op.add_column("transcripts", sa.Column("quality_warning", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("transcripts", "quality_warning")
