"""The steps of the sample tiers and the rollups that are due (wt.db.samples)."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine
from sqlmodel import Session

from wt.db import LOCAL_HOST_ID
from wt.db.models import Container, LogSample, MetricTier
from wt.db.samples import (
    HOUR,
    MINUTE,
    QUARTER,
    TIER_STEPS,
    due_rollups,
    minute_start,
    select_samples,
    upsert_samples,
)


def at(hour: int, minute: int) -> datetime:
    return datetime(2026, 1, 1, hour, minute, tzinfo=UTC)


def test_the_step_of_each_tier() -> None:
    assert TIER_STEPS == {
        MetricTier.MINUTE: MINUTE,
        MetricTier.QUARTER: QUARTER,
        MetricTier.HOUR: HOUR,
    }


def test_minute_start_drops_the_seconds() -> None:
    time = at(12, 7) + timedelta(seconds=59, microseconds=1)
    assert minute_start(time) == at(12, 7)


@pytest.mark.parametrize("minute", [1, 14, 16, 59])
def test_no_rollup_is_due_between_the_quarters(minute: int) -> None:
    assert due_rollups(at(12, minute)) == []


@pytest.mark.parametrize("minute", [15, 30, 45])
def test_a_quarter_rolls_up_the_minutes_of_the_last_hour(minute: int) -> None:
    [rollup] = due_rollups(at(12, minute))
    assert (rollup.source, rollup.target) == (MetricTier.MINUTE, MetricTier.QUARTER)
    assert (rollup.start, rollup.end) == (at(11, minute), at(12, minute))


def test_a_full_hour_also_rolls_up_the_quarters_of_the_last_6_hours() -> None:
    quarter, hour = due_rollups(at(12, 0))
    assert (quarter.source, quarter.target) == (MetricTier.MINUTE, MetricTier.QUARTER)
    assert (hour.source, hour.target) == (MetricTier.QUARTER, MetricTier.HOUR)
    assert (hour.start, hour.end) == (at(6, 0), at(12, 0))


def test_step_start_gives_the_target_step_of_a_row() -> None:
    quarter, hour = due_rollups(at(12, 0))
    assert quarter.step_start(at(11, 0)) == at(11, 0)
    assert quarter.step_start(at(11, 29)) == at(11, 15)
    assert hour.step_start(at(9, 45)) == at(9, 0)


def log_row(container_id: int, minute: int, lines: int) -> LogSample:
    return LogSample(
        container_id=container_id,
        tier=MetricTier.MINUTE,
        time=at(12, minute),
        lines=lines,
        durations=[lines, 0, 0, 0, 0, 0, 0],
    )


def test_upsert_adds_new_rows_and_replaces_the_values_of_known_rows(
    db_engine: Engine,
) -> None:
    with Session(db_engine) as session:
        container = Container(host_id=LOCAL_HOST_ID, name="web")
        session.add(container)
        session.flush()
        assert container.id is not None
        upsert_samples(session, LogSample, [log_row(container.id, 0, 1)])
        upsert_samples(
            session,
            LogSample,
            [log_row(container.id, 0, 5), log_row(container.id, 1, 7)],
        )
        upsert_samples(session, LogSample, [])
        session.commit()

    with Session(db_engine) as session:
        rows = session.exec(
            select_samples(LogSample, MetricTier.MINUTE, at(12, 0), at(12, 2))
        ).all()
    assert [(row.lines, row.durations[0]) for row in rows] == [(5, 5), (7, 7)]


def test_upsert_has_no_limit_on_the_number_of_rows(db_engine: Engine) -> None:
    """More values than SQLite allows in one statement (for example after a long pause)."""
    with Session(db_engine) as session:
        container = Container(host_id=LOCAL_HOST_ID, name="web")
        session.add(container)
        session.flush()
        assert container.id is not None
        start = at(0, 0)
        rows = [
            LogSample(
                container_id=container.id,
                tier=MetricTier.MINUTE,
                time=start + index * MINUTE,
                lines=index,
            )
            for index in range(3000)
        ]
        upsert_samples(session, LogSample, rows)
        session.commit()
        saved = session.exec(
            select_samples(LogSample, MetricTier.MINUTE, start, start + 3000 * MINUTE)
        ).all()
    assert len(saved) == 3000
