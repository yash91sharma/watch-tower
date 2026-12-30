"""Tests for the Alembic migrations in wt.db.migrations."""

import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import pytest
from alembic import command
from alembic.autogenerate.api import AutogenContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, Integer, event, inspect, text
from sqlmodel.sql.sqltypes import AutoString

from wt.db.engine import create_db_engine
from wt.db.migrate import alembic_config, head_revision, render_item, upgrade
from wt.db.models import UTCDateTime, metadata


@pytest.fixture
def empty_engine(tmp_path: Path) -> Iterator[Engine]:
    engine = create_db_engine(tmp_path)
    yield engine
    engine.dispose()


def head() -> str | None:
    return ScriptDirectory.from_config(alembic_config()).get_current_head()


def test_upgrade_from_empty_to_head(empty_engine: Engine) -> None:
    upgrade(empty_engine)

    tables = set(inspect(empty_engine).get_table_names())
    assert tables == set(metadata.tables) | {"alembic_version"}
    with empty_engine.connect() as conn:
        version = conn.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar_one()
    assert version == head()


def test_foreign_keys_are_on_after_upgrade(empty_engine: Engine) -> None:
    upgrade(empty_engine)

    with empty_engine.connect() as conn:
        assert conn.execute(text("PRAGMA foreign_keys")).scalar_one() == 1


def test_head_revision_is_the_alembic_head() -> None:
    assert head_revision() == head()


def test_each_migration_file_name_starts_with_its_revision() -> None:
    """head_revision() reads the file names, so each name must give its revision."""
    script = ScriptDirectory.from_config(alembic_config())

    for rev in script.walk_revisions():
        assert rev.path is not None
        assert Path(rev.path).name.startswith(f"{rev.revision}_"), rev.path


def test_a_start_at_head_does_not_import_alembic(empty_engine: Engine) -> None:
    """Alembic uses about 6 MiB of memory. WT needs it only when the DB is old."""
    upgrade(empty_engine)
    data_dir = Path(str(empty_engine.url.database)).parent
    code = (
        "import sys, pathlib, wt.main, wt.cli\n"
        "from wt.db import open_db\n"
        f"open_db(pathlib.Path({str(data_dir)!r})).dispose()\n"
        "print(sorted(m for m in sys.modules if m.split('.')[0] in ('alembic', 'mako')))"
    )

    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=Path(__file__).parents[3],
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout.strip() == "[]"


def test_upgrade_twice_changes_nothing(empty_engine: Engine) -> None:
    upgrade(empty_engine)
    upgrade(empty_engine)

    with empty_engine.connect() as conn:
        count = conn.execute(text("SELECT count(*) FROM alembic_version")).scalar_one()
    assert count == 1


def test_alembic_check_finds_no_drift(empty_engine: Engine) -> None:
    upgrade(empty_engine)

    with empty_engine.connect() as conn:
        config = alembic_config(conn)
        command.check(config)


def test_migrations_do_not_import_app_code() -> None:
    versions = Path(ScriptDirectory.from_config(alembic_config()).versions)

    for path in versions.glob("*.py"):
        source = path.read_text()
        assert "import wt" not in source, path.name
        assert "sqlmodel" not in source, path.name


def test_downgrade_to_base_removes_all_tables(empty_engine: Engine) -> None:
    upgrade(empty_engine)

    with empty_engine.begin() as conn:
        command.downgrade(alembic_config(conn), "base")

    assert set(inspect(empty_engine).get_table_names()) == {"alembic_version"}


def test_migration_0004_backfills_admin_passkey_user_id_and_downgrades(
    empty_engine: Engine,
) -> None:
    with empty_engine.begin() as conn:
        command.upgrade(alembic_config(conn), "0003")
        conn.execute(
            text(
                "INSERT INTO admin (id, password_hash, totp_secret, last_totp_step) "
                "VALUES (1, 'hash', 'secret', 10)"
            )
        )

    upgrade(empty_engine)

    with empty_engine.connect() as conn:
        command.check(alembic_config(conn))
        user_id = conn.execute(
            text("SELECT passkey_user_id FROM admin WHERE id = 1")
        ).scalar_one()
    assert isinstance(user_id, str)
    assert len(user_id) == 22
    assert "passkey" in inspect(empty_engine).get_table_names()

    with empty_engine.begin() as conn:
        command.downgrade(alembic_config(conn), "0003")

    tables = set(inspect(empty_engine).get_table_names())
    assert "passkey" not in tables
    admin_cols = {col["name"] for col in inspect(empty_engine).get_columns("admin")}
    assert "passkey_user_id" not in admin_cols


def test_migration_0005_clears_old_sessions_adds_browser_hash_and_downgrades(
    empty_engine: Engine,
) -> None:
    with empty_engine.begin() as conn:
        command.upgrade(alembic_config(conn), "0004")
        conn.execute(
            text(
                "INSERT INTO session (token_hash, created, expires, last_seen) "
                "VALUES ('old-hash', '2026-01-01 00:00:00', '2026-01-31 00:00:00', "
                "'2026-01-01 00:00:00')"
            )
        )

    upgrade(empty_engine)

    with empty_engine.connect() as conn:
        command.check(alembic_config(conn))
        count = conn.execute(text("SELECT count(*) FROM session")).scalar_one()
    assert count == 0
    session_cols = {
        col["name"]: col for col in inspect(empty_engine).get_columns("session")
    }
    assert "browser_hash" in session_cols
    assert session_cols["browser_hash"]["nullable"] is False

    with empty_engine.begin() as conn:
        command.downgrade(alembic_config(conn), "0004")

    session_cols = {col["name"] for col in inspect(empty_engine).get_columns("session")}
    assert "browser_hash" not in session_cols


def test_migration_0006_backfills_summary_status_adds_reason_and_downgrades(
    empty_engine: Engine,
) -> None:
    with empty_engine.begin() as conn:
        command.upgrade(alembic_config(conn), "0005")
        conn.execute(text("INSERT INTO host (id, name) VALUES (1, 'local')"))
        conn.execute(
            text(
                "INSERT INTO container (id, host_id, name, enabled, source_confirmed) "
                "VALUES (1, 1, 'web', 1, 0), (2, 1, 'db', 1, 0)"
            )
        )
        conn.execute(
            text(
                'INSERT INTO "update" '
                "(id, container_id, from_version, to_version, severity, summary, release_notes) "
                "VALUES "
                "(1, 1, '1.0', '1.1', 'normal', 'Fixes a bug.', '## 1.1'), "
                "(2, 2, '2.0', '2.1', 'critical', '', '## 2.1')"
            )
        )

    upgrade(empty_engine)

    with empty_engine.connect() as conn:
        command.check(alembic_config(conn))
        rows = conn.execute(
            text('SELECT id, summary_status, severity_reason FROM "update" ORDER BY id')
        ).fetchall()
    assert rows == [(1, "ok", ""), (2, "none", "")]
    update_cols = {
        col["name"]: col for col in inspect(empty_engine).get_columns("update")
    }
    assert update_cols["summary_status"]["nullable"] is False
    assert update_cols["severity_reason"]["nullable"] is False

    with empty_engine.begin() as conn:
        command.downgrade(alembic_config(conn), "0005")

    update_col_names = {
        col["name"] for col in inspect(empty_engine).get_columns("update")
    }
    assert update_col_names
    assert "summary_status" not in update_col_names
    assert "severity_reason" not in update_col_names


def test_migration_0007_creates_and_drops_alerts_and_notifications(
    empty_engine: Engine,
) -> None:
    with empty_engine.begin() as conn:
        command.upgrade(alembic_config(conn), "0006")
    assert "resource_alert" not in inspect(empty_engine).get_table_names()
    assert "notification" not in inspect(empty_engine).get_table_names()

    upgrade(empty_engine)

    with empty_engine.connect() as conn:
        command.check(alembic_config(conn))
    tables = set(inspect(empty_engine).get_table_names())
    assert {"resource_alert", "notification"} <= tables

    with empty_engine.begin() as conn:
        command.downgrade(alembic_config(conn), "0006")
    tables = set(inspect(empty_engine).get_table_names())
    assert "resource_alert" not in tables
    assert "notification" not in tables


def test_migration_0008_creates_and_drops_mcp_token(empty_engine: Engine) -> None:
    with empty_engine.begin() as conn:
        command.upgrade(alembic_config(conn), "0007")
    assert "mcp_token" not in inspect(empty_engine).get_table_names()

    upgrade(empty_engine)

    with empty_engine.connect() as conn:
        command.check(alembic_config(conn))
    assert "mcp_token" in inspect(empty_engine).get_table_names()

    with empty_engine.begin() as conn:
        command.downgrade(alembic_config(conn), "0007")
    assert "mcp_token" not in inspect(empty_engine).get_table_names()


HEALTH_COLUMNS = {
    "uptime_url",
    "uptime_interval_minutes",
    "uptime_failures",
    "crash_alert",
    "crash_wait_minutes",
}


def test_migration_0009_adds_and_drops_the_health_columns(
    empty_engine: Engine,
) -> None:
    with empty_engine.begin() as conn:
        command.upgrade(alembic_config(conn), "0008")
        conn.execute(text("INSERT INTO host (id, name) VALUES (1, 'local')"))
        conn.execute(
            text(
                "INSERT INTO container (host_id, name, enabled, source_confirmed) "
                "VALUES (1, 'app', 1, 0)"
            )
        )

    upgrade(empty_engine)

    with empty_engine.connect() as conn:
        command.check(alembic_config(conn))
        row = conn.execute(
            text(
                "SELECT uptime_url, uptime_interval_minutes, uptime_failures, "
                "crash_alert, crash_wait_minutes FROM container WHERE name = 'app'"
            )
        ).one()
    # An old container uses the Settings defaults.
    assert tuple(row) == (None, None, None, None, None)

    with empty_engine.begin() as conn:
        command.downgrade(alembic_config(conn), "0008")
    columns = {col["name"] for col in inspect(empty_engine).get_columns("container")}
    assert not columns & HEALTH_COLUMNS
    assert "release_source" in columns


def test_migration_0010_backfills_session_verified_at_and_downgrades(
    empty_engine: Engine,
) -> None:
    with empty_engine.begin() as conn:
        command.upgrade(alembic_config(conn), "0009")
        conn.execute(
            text(
                "INSERT INTO session (token_hash, browser_hash, created, expires, last_seen) "
                "VALUES ('tok', 'brw', '2026-01-01 10:00:00', '2026-01-01 10:05:00', "
                "'2026-01-01 10:02:00')"
            )
        )

    upgrade(empty_engine)

    with empty_engine.connect() as conn:
        command.check(alembic_config(conn))
        verified_at = conn.execute(
            text("SELECT verified_at FROM session WHERE token_hash = 'tok'")
        ).scalar_one()
    assert verified_at == "2026-01-01 10:00:00"
    session_cols = {
        col["name"]: col for col in inspect(empty_engine).get_columns("session")
    }
    assert session_cols["verified_at"]["nullable"] is False

    with empty_engine.begin() as conn:
        command.downgrade(alembic_config(conn), "0009")
    col_names = {col["name"] for col in inspect(empty_engine).get_columns("session")}
    assert "verified_at" not in col_names


LOG_COLUMNS = {
    "image_id",
    "alert_errors",
    "alert_slow",
    "alert_log_errors",
    "alert_auth",
    "alert_error_percent",
    "alert_min_requests",
    "alert_p95_ms",
    "alert_error_lines",
    "alert_failed_logins",
}
EVENT_COLUMNS = {"detail", "impact_label", "impact_worse"}
LOG_TABLES = {"log_sample", "error_type", "error_type_count"}


def test_migration_0011_adds_the_log_tables_and_columns_and_downgrades(
    empty_engine: Engine,
) -> None:
    with empty_engine.begin() as conn:
        command.upgrade(alembic_config(conn), "0010")
        conn.execute(text("INSERT INTO host (id, name) VALUES (1, 'local')"))
        conn.execute(
            text(
                "INSERT INTO container (id, host_id, name, enabled, source_confirmed) "
                "VALUES (1, 1, 'app', 1, 0)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO event (container_id, kind, time) "
                "VALUES (1, 'down', '2026-01-01 10:00:00')"
            )
        )

    upgrade(empty_engine)

    with empty_engine.connect() as conn:
        command.check(alembic_config(conn))
        container = conn.execute(
            text(
                "SELECT image_id, alert_errors, alert_slow, alert_log_errors, "
                "alert_auth, alert_error_percent, alert_min_requests, alert_p95_ms, "
                "alert_error_lines, alert_failed_logins FROM container"
            )
        ).one()
        event = conn.execute(
            text("SELECT detail, impact_label, impact_worse FROM event")
        ).one()
    # Old rows use the Settings defaults and have no detail.
    assert set(container) == {None}
    assert set(event) == {None}
    assert LOG_TABLES <= set(inspect(empty_engine).get_table_names())

    with empty_engine.begin() as conn:
        command.downgrade(alembic_config(conn), "0010")
    db = inspect(empty_engine)
    assert not LOG_TABLES & set(db.get_table_names())
    assert not LOG_COLUMNS & {col["name"] for col in db.get_columns("container")}
    assert not EVENT_COLUMNS & {col["name"] for col in db.get_columns("event")}


@pytest.mark.parametrize(
    ("obj", "expected"),
    [
        (AutoString(), "sa.String()"),
        (UTCDateTime(), "sa.DateTime()"),
        (Integer(), False),
    ],
)
def test_render_item_writes_plain_types(obj: object, expected: str | bool) -> None:
    context = cast(AutogenContext, None)

    assert render_item("type", obj, context) == expected


def test_alembic_command_upgrades_the_db_in_data_dir(tmp_path: Path) -> None:
    alembic = Path(sys.executable).with_name("alembic")
    env = {**os.environ, "WT_DATA_DIR": str(tmp_path)}

    result = subprocess.run(
        [alembic, "upgrade", "head"],
        cwd=Path(__file__).parents[3],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    engine = create_db_engine(tmp_path)
    try:
        assert "container" in inspect(engine).get_table_names()
    finally:
        engine.dispose()


def test_an_upgrade_that_stops_changes_nothing(tmp_path: Path) -> None:
    """WT can stop during an upgrade (a kill, a full disk). The next start must work."""

    class StopError(Exception):
        pass

    def stop_at_the_last_table(
        _connection: object, _cursor: object, statement: str, *_: object
    ) -> None:
        if "CREATE TABLE error_type_count" in statement:
            raise StopError

    engine = create_db_engine(tmp_path)
    event.listen(engine, "before_cursor_execute", stop_at_the_last_table)
    with pytest.raises(StopError):
        upgrade(engine)

    assert inspect(engine).get_table_names() == []
    event.remove(engine, "before_cursor_execute", stop_at_the_last_table)
    upgrade(engine)
    assert "error_type_count" in inspect(engine).get_table_names()
    engine.dispose()
