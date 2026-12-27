"""The sample tables (VM, container and log rows): the time steps of the tiers, the
rollups from a short tier to a longer one, and the shared queries.

At each 15-min boundary, WT makes the row of each quarter of the last hour again from the
minutes. At each hour, it also makes the row of each hour of the last 6 hours again from
the quarters. Thus a short stop of WT loses no step, and a second rollup of a step gives
the same row.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import inspect
from sqlalchemy.dialects.sqlite import insert
from sqlmodel import Session, col, select
from sqlmodel.sql.expression import SelectOfScalar

from wt.db.models import ContainerSample, LogSample, MetricTier, VmSample

MINUTE = timedelta(minutes=1)
QUARTER = timedelta(minutes=15)
HOUR = timedelta(hours=1)
TIER_STEPS = {
    MetricTier.MINUTE: MINUTE,
    MetricTier.QUARTER: QUARTER,
    MetricTier.HOUR: HOUR,
}


def minute_start(time: datetime) -> datetime:
    return time.replace(second=0, microsecond=0)


@dataclass(frozen=True)
class Rollup:
    """Make the `target` rows from the `source` rows in [start, end)."""

    source: MetricTier
    target: MetricTier
    start: datetime
    end: datetime

    def step_start(self, time: datetime) -> datetime:
        """The start of the target step that has `time`."""
        step = TIER_STEPS[self.target]
        return self.start + (time - self.start) // step * step


def due_rollups(now: datetime) -> list[Rollup]:
    """The rollups to do at `now` (the start of a minute), in order."""
    if now.minute % 15:
        return []
    rollups = [Rollup(MetricTier.MINUTE, MetricTier.QUARTER, now - 4 * QUARTER, now)]
    if now.minute == 0:
        rollups.append(Rollup(MetricTier.QUARTER, MetricTier.HOUR, now - 6 * HOUR, now))
    return rollups


def select_samples[T: (ContainerSample, LogSample, VmSample)](
    table: type[T], tier: MetricTier, start: datetime, end: datetime
) -> SelectOfScalar[T]:
    """The rows of a tier in [start, end), oldest first."""
    return (
        select(table)
        .where(col(table.tier) == tier, col(table.time) >= start, col(table.time) < end)
        .order_by(col(table.time))
    )


def upsert_samples[T: (ContainerSample, LogSample, VmSample)](
    session: Session, table: type[T], rows: Sequence[T]
) -> None:
    """Add the rows, or replace the values of the rows with the same key."""
    if not rows:
        return
    insert_rows = insert(table)
    keys = [column.name for column in inspect(table).primary_key]
    values = {
        name: insert_rows.excluded[name]
        for name in table.model_fields
        if name not in keys
    }
    session.connection().execute(
        insert_rows.on_conflict_do_update(index_elements=keys, set_=values),
        [row.model_dump() for row in rows],
    )
