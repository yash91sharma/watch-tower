"""Tests for wt.logs.store with a real DB."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import Engine
from sqlmodel import Session, col, select

from wt.db import LOCAL_HOST_ID
from wt.db.models import Container, LogSample
from wt.logs.counts import Counts
from wt.logs.store import LogMinute, save_minutes

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def test_a_save_does_not_change_the_rows_of_other_containers(
    db_engine: Engine,
) -> None:
    with Session(db_engine) as session:
        session.add_all(
            Container(host_id=LOCAL_HOST_ID, name=name) for name in ("app", "db")
        )
        session.commit()
    now = T0 + timedelta(minutes=1)
    save_minutes(db_engine, {("app", T0): LogMinute(Counts(lines=3))}, now)

    save_minutes(db_engine, {("db", T0): LogMinute(Counts(lines=5))}, now)

    with Session(db_engine) as session:
        rows = session.exec(
            select(Container.name, LogSample.lines)
            .join(LogSample, col(LogSample.container_id) == col(Container.id))
            .order_by(Container.name)
        ).all()
    assert [tuple(row) for row in rows] == [("app", 3), ("db", 5)]


def test_a_container_with_no_row_does_not_stop_the_save_of_the_others(
    db_engine: Engine,
) -> None:
    """The save of a new container can fail, for example on a full disk."""
    with Session(db_engine) as session:
        session.add(Container(host_id=LOCAL_HOST_ID, name="app"))
        session.commit()
    minutes = {(name, T0): LogMinute(Counts(lines=3)) for name in ("app", "new")}

    save_minutes(db_engine, minutes, T0 + timedelta(minutes=1))

    with Session(db_engine) as session:
        assert session.exec(select(LogSample.lines)).all() == [3]
