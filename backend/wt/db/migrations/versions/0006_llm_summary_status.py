"""llm_summary_status

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-04 18:33:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SUMMARY_STATUS = sa.Enum(
    "none", "ok", "failed", name="summarystatus", native_enum=False
)


def upgrade() -> None:
    op.add_column("update", sa.Column("summary_status", SUMMARY_STATUS, nullable=True))
    op.add_column("update", sa.Column("severity_reason", sa.String(), nullable=True))
    op.execute(
        sa.text(
            'UPDATE "update" SET '
            "summary_status = CASE WHEN summary != '' THEN 'ok' ELSE 'none' END, "
            "severity_reason = ''"
        )
    )
    with op.batch_alter_table("update") as batch_op:
        batch_op.alter_column(
            "summary_status", existing_type=SUMMARY_STATUS, nullable=False
        )
        batch_op.alter_column(
            "severity_reason", existing_type=sa.String(), nullable=False
        )


def downgrade() -> None:
    with op.batch_alter_table("update") as batch_op:
        batch_op.drop_column("severity_reason")
        batch_op.drop_column("summary_status")
