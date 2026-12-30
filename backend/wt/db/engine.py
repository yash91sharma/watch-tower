"""SQLite engine for `{WT_DATA_DIR}/wt.db`.

Use sync SQLModel sessions: `with Session(engine) as session: ...`. FastAPI runs sync
code in threads, so a connection can move to another thread (`check_same_thread=False`).
No pool (NullPool): each connection closes when it comes back. A pool keeps a connection
open when a thread gives it back after `dispose()` (for example at shutdown).
"""

from pathlib import Path
from sqlite3 import Connection as SQLiteConnection

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.pool import ConnectionPoolEntry, NullPool

DB_FILE = "wt.db"
BUSY_TIMEOUT_MS = 5000


def create_db_engine(data_dir: Path) -> Engine:
    """Make the data dir and the DB file (mode 600) if needed. Give the engine."""
    data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    data_dir.chmod(0o700)
    db_file = data_dir / DB_FILE
    # SQLite gives the -wal and -shm files the same mode as the DB file.
    db_file.touch(mode=0o600, exist_ok=True)
    db_file.chmod(0o600)

    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={
            "check_same_thread": False,
            "timeout": BUSY_TIMEOUT_MS / 1000,
        },
        poolclass=NullPool,
        # The errors go to the log. They must not show the values.
        hide_parameters=True,
    )
    # journal_mode=WAL is stored in the DB header, so run it once per engine.
    wal_ready = False

    def _set_pragmas(
        dbapi_connection: SQLiteConnection, _record: ConnectionPoolEntry
    ) -> None:
        nonlocal wal_ready
        cursor = dbapi_connection.cursor()
        if not wal_ready:
            cursor.execute("PRAGMA journal_mode=WAL")
            wal_ready = True
        # With WAL, NORMAL does no fsync on each commit, and the DB cannot become corrupt.
        # A power loss or an OS crash can lose the last commits. A WT crash loses nothing.
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    event.listen(engine, "connect", _set_pragmas)
    return engine
