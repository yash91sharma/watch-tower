"""passkeys

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-02 20:20:00.000000
"""

import secrets
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("admin", sa.Column("passkey_user_id", sa.String(), nullable=True))
    conn = op.get_bind()
    rows = conn.execute(
        sa.text("SELECT id FROM admin WHERE passkey_user_id IS NULL")
    ).fetchall()
    for (admin_id,) in rows:
        conn.execute(
            sa.text("UPDATE admin SET passkey_user_id = :uid WHERE id = :id"),
            {"uid": secrets.token_urlsafe(16), "id": admin_id},
        )
    with op.batch_alter_table("admin") as batch_op:
        batch_op.alter_column(
            "passkey_user_id", existing_type=sa.String(), nullable=False
        )

    op.create_table(
        "passkey",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("credential_id", sa.String(), nullable=False),
        sa.Column("public_key", sa.String(), nullable=False),
        sa.Column("sign_count", sa.Integer(), nullable=False),
        sa.Column("rp_id", sa.String(), nullable=False),
        sa.Column("transports", sa.JSON(), nullable=False),
        sa.Column("backed_up", sa.Boolean(), nullable=False),
        sa.Column("label", sa.String(), nullable=False),
        sa.Column("created", sa.DateTime(), nullable=False),
        sa.Column("last_used", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_passkey")),
        sa.UniqueConstraint("credential_id", name=op.f("uq_passkey_credential_id")),
    )


def downgrade() -> None:
    op.drop_table("passkey")
    with op.batch_alter_table("admin") as batch_op:
        batch_op.drop_column("passkey_user_id")
