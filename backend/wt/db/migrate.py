"""Run the Alembic migrations. WT runs `upgrade` at start.

Alembic uses about 6 MiB of memory. When the DB is already at the newest revision,
`upgrade` does not import it. Each migration file name starts with its revision
("0009_health_checks.py"), so WT finds the newest revision from the file names.

Make a new migration in wt_dev after a change to wt/db/models.py:
    WT_DATA_DIR=/tmp/wt-alembic uv run alembic upgrade head
    WT_DATA_DIR=/tmp/wt-alembic uv run alembic revision --autogenerate -m "<what changed>"
    uv run ruff format wt/db/migrations
"""

from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from sqlalchemy import Connection, Engine
from sqlmodel.sql.sqltypes import AutoString

from wt.db.models import UTCDateTime

if TYPE_CHECKING:
    from alembic.autogenerate.api import AutogenContext
    from alembic.config import Config

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def alembic_config(connection: Connection | None = None) -> Config:
    """Give the Alembic config. With a connection, Alembic uses it (see env.py)."""
    from alembic.config import Config

    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    config.attributes["connection"] = connection
    return config


def head_revision() -> str:
    """The newest revision: the largest prefix of the migration file names."""
    files = (MIGRATIONS_DIR / "versions").glob("[0-9]*_*.py")
    return max(path.name.partition("_")[0] for path in files)


def _current_revision(connection: Connection) -> str | None:
    """The revision of the DB. None for a new DB (no alembic_version table)."""
    table = connection.exec_driver_sql(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'alembic_version'"
    ).first()
    if table is None:
        return None
    return connection.exec_driver_sql(
        "SELECT version_num FROM alembic_version"
    ).scalar()


def upgrade(engine: Engine) -> None:
    """Upgrade the DB to the newest revision. Import Alembic only when the DB is old."""
    with engine.connect() as connection:
        if _current_revision(connection) == head_revision():
            return
        from alembic import command

        # End the transaction of the read: the pragma below must run outside a transaction.
        connection.rollback()
        # SQLite changes a table with a copy, so foreign keys must be off.
        # The pragma has no effect inside a transaction, so set it first.
        connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        connection.commit()
        with connection.begin():
            # Python does not start a transaction for CREATE and ALTER. With this one, an
            # upgrade that stops (a kill, a full disk) changes nothing.
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            command.upgrade(alembic_config(connection), "head")
        connection.exec_driver_sql("PRAGMA foreign_keys=ON")
        connection.commit()


def render_item(
    type_: str, obj: Any, autogen_context: AutogenContext
) -> str | Literal[False]:
    """Write plain SQLAlchemy types in new migrations, so that they do not import app code."""
    if type_ == "type" and isinstance(obj, AutoString):
        return "sa.String()"
    if type_ == "type" and isinstance(obj, UTCDateTime):
        return "sa.DateTime()"
    return False
