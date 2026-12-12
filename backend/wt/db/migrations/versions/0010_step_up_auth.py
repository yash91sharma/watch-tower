"""step_up_auth

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-11 18:10:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("session", sa.Column("verified_at", sa.DateTime(), nullable=True))
    op.execute(sa.text("UPDATE session SET verified_at = created"))
    with op.batch_alter_table("session") as batch_op:
        batch_op.alter_column(
            "verified_at", existing_type=sa.DateTime(), nullable=False
        )


def downgrade() -> None:
    with op.batch_alter_table("session") as batch_op:
        batch_op.drop_column("verified_at")
