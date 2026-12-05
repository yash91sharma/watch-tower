"""alerts_and_notifications

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-04 21:05:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ALERT_KIND = sa.Enum(
    "vm_cpu",
    "vm_memory",
    "vm_load",
    "vm_disk",
    "vm_swap",
    "container_cpu",
    "container_memory",
    name="alertkind",
    native_enum=False,
)
SEVERITY = sa.Enum("critical", "normal", name="severity", native_enum=False)
ALERT_TRIGGER = sa.Enum("threshold", "anomaly", name="alerttrigger", native_enum=False)
NOTIFICATION_KIND = sa.Enum(
    "alert",
    "health",
    "update",
    "custom",
    name="notificationkind",
    native_enum=False,
)
NOTIFICATION_PRIORITY = sa.Enum(
    "high", "default", name="notificationpriority", native_enum=False
)


def upgrade() -> None:
    op.create_table(
        "resource_alert",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("host_id", sa.Integer(), nullable=False),
        sa.Column("alert_key", sa.String(), nullable=False),
        sa.Column("kind", ALERT_KIND, nullable=False),
        sa.Column("severity", SEVERITY, nullable=False),
        sa.Column("trigger", ALERT_TRIGGER, nullable=False),
        sa.Column("container_name", sa.String(), nullable=True),
        sa.Column("app_label", sa.String(), nullable=True),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("message", sa.String(), nullable=False),
        sa.Column("detail", sa.String(), nullable=False),
        sa.Column("llm_used", sa.Boolean(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("resolved_at", sa.DateTime(), nullable=True),
        sa.Column("notified_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(
            ["host_id"],
            ["host.id"],
            name="fk_resource_alert_host_id_host",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_resource_alert"),
    )
    op.create_index(
        "ix_resource_alert_host_id_resolved_at",
        "resource_alert",
        ["host_id", "resolved_at"],
    )
    op.create_index(
        "ix_resource_alert_host_id_alert_key_started_at",
        "resource_alert",
        ["host_id", "alert_key", "started_at"],
    )
    op.create_table(
        "notification",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("kind", NOTIFICATION_KIND, nullable=False),
        sa.Column("priority", NOTIFICATION_PRIORITY, nullable=False),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("body", sa.String(), nullable=False),
        sa.Column("path", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("read_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_notification"),
    )
    op.create_index(
        "ix_notification_created_at",
        "notification",
        ["created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_notification_created_at", table_name="notification")
    op.drop_table("notification")
    op.drop_index(
        "ix_resource_alert_host_id_alert_key_started_at", table_name="resource_alert"
    )
    op.drop_index("ix_resource_alert_host_id_resolved_at", table_name="resource_alert")
    op.drop_table("resource_alert")
