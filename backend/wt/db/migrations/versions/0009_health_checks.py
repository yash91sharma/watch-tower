"""health_checks

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-10 12:00:00.000000
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The health check overrides of a container. Null: no URL, or the Settings default.
COLUMNS: list[tuple[str, sa.types.TypeEngine[Any]]] = [
    ("uptime_url", sa.String()),
    ("uptime_interval_minutes", sa.Integer()),
    ("uptime_failures", sa.Integer()),
    ("crash_alert", sa.Boolean()),
    ("crash_wait_minutes", sa.Integer()),
]


def upgrade() -> None:
    with op.batch_alter_table("container") as batch:
        for name, type_ in COLUMNS:
            batch.add_column(sa.Column(name, type_, nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("container") as batch:
        for name, _ in reversed(COLUMNS):
            batch.drop_column(name)
