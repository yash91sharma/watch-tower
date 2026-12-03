"""session_lock

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-03 09:15:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(sa.text("DELETE FROM session"))
    with op.batch_alter_table("session") as batch_op:
        batch_op.add_column(sa.Column("browser_hash", sa.String(), nullable=False))


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM session"))
    with op.batch_alter_table("session") as batch_op:
        batch_op.drop_column("browser_hash")
