"""web push

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-02 12:35:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "push_subscription",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("endpoint_hash", sa.String(), nullable=False),
        sa.Column("endpoint", sa.String(), nullable=False),
        sa.Column("p256dh", sa.String(), nullable=False),
        sa.Column("auth", sa.String(), nullable=False),
        sa.Column("label", sa.String(), nullable=False),
        sa.Column("created", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_push_subscription")),
        sa.UniqueConstraint(
            "endpoint_hash", name=op.f("uq_push_subscription_endpoint_hash")
        ),
    )
    op.execute(
        "DELETE FROM setting WHERE key IN ('ntfy_url', 'ntfy_topic', 'public_url')"
    )


def downgrade() -> None:
    op.drop_table("push_subscription")
