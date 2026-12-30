"""Save the log counts and the error types of the minutes, and roll the counts up."""

from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from datetime import datetime

from sqlalchemy import Engine
from sqlmodel import Session, select

from wt.db import local_containers
from wt.db.models import (
    ErrorSource,
    ErrorType,
    ErrorTypeCount,
    LogSample,
    MetricTier,
)
from wt.db.samples import Rollup, due_rollups, select_samples, upsert_samples
from wt.logs.counts import Counts, sample_counts
from wt.logs.error_types import MAX_TYPES, type_key

# (container name, the start of the minute).
MinuteKey = tuple[str, datetime]


@dataclass
class LogMinute:
    """The counts and error types of one container in one minute."""

    counts: Counts = field(default_factory=Counts)
    # (source, text) -> count.
    errors: dict[tuple[ErrorSource, str], int] = field(
        default_factory=dict[tuple[ErrorSource, str], int]
    )

    def add_error(self, source: ErrorSource, text: str) -> None:
        self.errors[source, text] = self.errors.get((source, text), 0) + 1


def save_minutes(
    engine: Engine, minutes: Mapping[MinuteKey, LogMinute], now: datetime
) -> None:
    """Save the minutes before `now`, their error types and the rollups that are due, in
    one transaction. A container has no row if its save failed (for example a full disk): WT
    skips it, and saves the others.
    """
    with Session(engine) as session:
        ids = {
            row.name: row.id for row in local_containers(session) if row.id is not None
        }
        by_id = {
            (ids[name], start): minute
            for (name, start), minute in minutes.items()
            if name in ids
        }
        _save_counts(session, by_id, now)
        for (container_id, start), minute in by_id.items():
            if minute.errors:
                _save_errors(session, container_id, start, minute.errors)
        for rollup in due_rollups(now):
            _roll_up(session, rollup)
        session.commit()


def _save_counts(
    session: Session, minutes: Mapping[tuple[int, datetime], LogMinute], now: datetime
) -> None:
    """A minute that WT saved before a restart gets the new lines too."""
    if not minutes:
        return
    totals = {key: minute.counts for key, minute in minutes.items()}
    first = min(start for _, start in minutes)
    for row in session.exec(
        select_samples(LogSample, MetricTier.MINUTE, first, now)
    ).all():
        if (counts := totals.get((row.container_id, row.time))) is not None:
            # A new object: the minute must not change, because a failed save comes again.
            totals[row.container_id, row.time] = Counts.total(
                [counts, sample_counts(row)]
            )
    _upsert_counts(session, MetricTier.MINUTE, totals)


def _upsert_counts(
    session: Session,
    tier: MetricTier,
    counts: Mapping[tuple[int, datetime], Counts],
) -> None:
    upsert_samples(
        session,
        LogSample,
        [
            LogSample(container_id=container_id, tier=tier, time=time, **asdict(item))
            for (container_id, time), item in counts.items()
        ],
    )


def _save_errors(
    session: Session,
    container_id: int,
    minute: datetime,
    errors: Mapping[tuple[ErrorSource, str], int],
) -> None:
    """Add the errors to the counts of their types. WT does not save a new type when the
    container already has `MAX_TYPES`.
    """
    known = {
        item.key: item
        for item in session.exec(
            select(ErrorType).where(ErrorType.container_id == container_id)
        )
    }
    hour = minute.replace(minute=0)
    for (source, text), count in errors.items():
        key = type_key(text)
        item = known.get(key)
        if item is None:
            if len(known) >= MAX_TYPES:
                continue
            item = known[key] = ErrorType(
                container_id=container_id,
                source=source,
                key=key,
                text=text,
                first_seen=minute,
                last_seen=minute,
            )
            session.add(item)
            session.flush()
        assert item.id is not None  # noqa: S101
        item.last_seen = max(item.last_seen, minute)
        row = session.get(ErrorTypeCount, (item.id, hour))
        if row is None:
            row = ErrorTypeCount(error_type_id=item.id, time=hour, count=0)
            session.add(row)
        row.count += count


def _roll_up(session: Session, rollup: Rollup) -> None:
    """Save the sums of the `source` rows (the metrics save averages)."""
    steps: dict[tuple[int, datetime], Counts] = {}
    for row in session.exec(
        select_samples(LogSample, rollup.source, rollup.start, rollup.end)
    ):
        key = (row.container_id, rollup.step_start(row.time))
        steps.setdefault(key, Counts()).add(sample_counts(row))
    _upsert_counts(session, rollup.target, steps)
