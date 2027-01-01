"""was_running

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-31 18:40:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("container") as batch:
        batch.add_column(sa.Column("was_running", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.execute(
        sa.text(
            "DELETE FROM event"
            " WHERE kind IN"
            " ('not_started', 'crash_restarted', 'crashed_often', 'cert_ends')"
        )
    )
    with op.batch_alter_table("container") as batch:
        batch.drop_column("was_running")
