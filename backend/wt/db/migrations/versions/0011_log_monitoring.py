"""log_monitoring

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-24 03:08:23.147509
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TIER = sa.Enum("1m", "15m", "1h", name="metrictier", native_enum=False)
SOURCE = sa.Enum("log", "request", name="errorsource", native_enum=False)
OLD_ALERT_KINDS = (
    "vm_cpu",
    "vm_memory",
    "vm_load",
    "vm_disk",
    "vm_swap",
    "container_cpu",
    "container_memory",
)
NEW_ALERT_KINDS = (
    "container_errors",
    "container_slow",
    "container_log_errors",
    "container_auth",
)
# The traffic and log alert overrides of a container. Null: the Settings preset.
CONTAINER_COLUMNS: list[tuple[str, sa.types.TypeEngine[Any]]] = [
    ("image_id", sa.String()),
    ("alert_errors", sa.Boolean()),
    ("alert_slow", sa.Boolean()),
    ("alert_log_errors", sa.Boolean()),
    ("alert_auth", sa.Boolean()),
    ("alert_error_percent", sa.Float()),
    ("alert_min_requests", sa.Integer()),
    ("alert_p95_ms", sa.Integer()),
    ("alert_error_lines", sa.Integer()),
    ("alert_failed_logins", sa.Integer()),
]
EVENT_COLUMNS: list[tuple[str, sa.types.TypeEngine[Any]]] = [
    ("detail", sa.String()),
    ("impact_label", sa.String()),
    ("impact_worse", sa.Boolean()),
]
COUNT_COLUMNS = (
    "lines",
    "warnings",
    "errors",
    "requests",
    "status_2xx",
    "status_3xx",
    "status_4xx",
    "status_5xx",
    "failed_logins",
    "gateway_errors",
)


def _alert_kind(kinds: Sequence[str]) -> sa.Enum:
    return sa.Enum(*kinds, name="alertkind", native_enum=False)


def upgrade() -> None:
    op.create_table(
        "error_type",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("container_id", sa.Integer(), nullable=False),
        sa.Column("source", SOURCE, nullable=False),
        sa.Column("key", sa.String(), nullable=False),
        sa.Column("text", sa.String(), nullable=False),
        sa.Column("first_seen", sa.DateTime(), nullable=False),
        sa.Column("last_seen", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["container_id"],
            ["container.id"],
            name=op.f("fk_error_type_container_id_container"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_error_type")),
        sa.UniqueConstraint(
            "container_id", "key", name=op.f("uq_error_type_container_id_key")
        ),
    )
    with op.batch_alter_table("error_type") as batch:
        batch.create_index(batch.f("ix_error_type_last_seen"), ["last_seen"])

    op.create_table(
        "log_sample",
        sa.Column("container_id", sa.Integer(), nullable=False),
        sa.Column("tier", TIER, nullable=False),
        sa.Column("time", sa.DateTime(), nullable=False),
        *(sa.Column(name, sa.Integer(), nullable=False) for name in COUNT_COLUMNS),
        sa.Column("durations", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(
            ["container_id"],
            ["container.id"],
            name=op.f("fk_log_sample_container_id_container"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "container_id", "tier", "time", name=op.f("pk_log_sample")
        ),
    )
    with op.batch_alter_table("log_sample") as batch:
        batch.create_index(batch.f("ix_log_sample_tier_time"), ["tier", "time"])

    op.create_table(
        "error_type_count",
        sa.Column("error_type_id", sa.Integer(), nullable=False),
        sa.Column("time", sa.DateTime(), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["error_type_id"],
            ["error_type.id"],
            name=op.f("fk_error_type_count_error_type_id_error_type"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "error_type_id", "time", name=op.f("pk_error_type_count")
        ),
    )
    with op.batch_alter_table("error_type_count") as batch:
        batch.create_index(batch.f("ix_error_type_count_time"), ["time"])

    with op.batch_alter_table("container") as batch:
        for name, type_ in CONTAINER_COLUMNS:
            batch.add_column(sa.Column(name, type_, nullable=True))
    with op.batch_alter_table("event") as batch:
        for name, type_ in EVENT_COLUMNS:
            batch.add_column(sa.Column(name, type_, nullable=True))
    # The new kind names are longer: the column gets a longer VARCHAR.
    with op.batch_alter_table("resource_alert") as batch:
        batch.alter_column(
            "kind",
            existing_type=_alert_kind(OLD_ALERT_KINDS),
            type_=_alert_kind(OLD_ALERT_KINDS + NEW_ALERT_KINDS),
            existing_nullable=False,
        )


def downgrade() -> None:
    # The old enum cannot hold the new kinds.
    op.execute(
        sa.text("DELETE FROM resource_alert WHERE kind IN :kinds").bindparams(
            sa.bindparam("kinds", NEW_ALERT_KINDS, expanding=True)
        )
    )
    with op.batch_alter_table("resource_alert") as batch:
        batch.alter_column(
            "kind",
            existing_type=_alert_kind(OLD_ALERT_KINDS + NEW_ALERT_KINDS),
            type_=_alert_kind(OLD_ALERT_KINDS),
            existing_nullable=False,
        )
    op.execute(sa.text("DELETE FROM event WHERE kind = 'version_changed'"))
    with op.batch_alter_table("event") as batch:
        for name, _ in reversed(EVENT_COLUMNS):
            batch.drop_column(name)
    with op.batch_alter_table("container") as batch:
        for name, _ in reversed(CONTAINER_COLUMNS):
            batch.drop_column(name)
    op.drop_table("error_type_count")
    op.drop_table("log_sample")
    op.drop_table("error_type")
