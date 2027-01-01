"""The alert rows in the DB: read the open alerts, and open, close and change alerts."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import Engine, func
from sqlmodel import Session, col, select, update

from wt.alerts.traffic import TRAFFIC_KINDS
from wt.db import LOCAL_HOST_ID
from wt.db.models import (
    AlertKind,
    AlertTrigger,
    Event,
    EventKind,
    LogSample,
    MetricTier,
    ResourceAlert,
    Severity,
)
from wt.db.samples import HOUR, select_samples
from wt.logs.counts import Counts, sample_counts
from wt.logs.impact import impact

# A closed alert does not open again for this long.
COOLDOWN = {
    AlertTrigger.THRESHOLD: timedelta(minutes=15),
    AlertTrigger.ANOMALY: timedelta(minutes=30),
}

# WT checks an update 60 minutes after it. It does not check an update that is more than 2
# hours old (for example after a stop of WT).
IMPACT_DELAY = timedelta(minutes=60)
_IMPACT_MAX_AGE = timedelta(hours=2)


def active_alerts(session: Session) -> list[ResourceAlert]:
    """Active alerts for the local host, critical first, then newest first."""
    rows = list(
        session.exec(
            select(ResourceAlert).where(
                ResourceAlert.host_id == LOCAL_HOST_ID,
                col(ResourceAlert.resolved_at).is_(None),
            )
        ).all()
    )
    rows.sort(
        key=lambda row: (
            0 if row.severity is Severity.CRITICAL else 1,
            -row.started_at.timestamp(),
        )
    )
    return rows


def open_traffic_alerts(session: Session) -> list[ResourceAlert]:
    """The open traffic and log alerts."""
    return list(
        session.exec(
            select(ResourceAlert).where(
                col(ResourceAlert.resolved_at).is_(None),
                col(ResourceAlert.kind).in_(TRAFFIC_KINDS),
            )
        )
    )


@dataclass(frozen=True)
class AlertState:
    """The open alerts and the last close times, by alert key."""

    active: dict[str, ResourceAlert]
    last_resolved: dict[str, datetime]

    def can_open(self, key: str, trigger: AlertTrigger, now: datetime) -> bool:
        """False if the alert is open, or if it closed a short time ago."""
        if key in self.active:
            return False
        closed = self.last_resolved.get(key)
        return closed is None or now - closed >= COOLDOWN[trigger]


def load_alert_state(
    session: Session, kinds: Collection[AlertKind], now: datetime
) -> AlertState:
    """The state of the alerts of these kinds."""
    resolved = session.exec(
        select(ResourceAlert.alert_key, func.max(ResourceAlert.resolved_at))
        .where(
            ResourceAlert.host_id == LOCAL_HOST_ID,
            col(ResourceAlert.kind).in_(kinds),
            col(ResourceAlert.resolved_at) >= now - max(COOLDOWN.values()),
        )
        .group_by(col(ResourceAlert.alert_key))
    ).all()
    return AlertState(
        active={
            row.alert_key: row for row in active_alerts(session) if row.kind in kinds
        },
        last_resolved={key: time for key, time in resolved if time is not None},
    )


def resolve_alerts(
    engine: Engine,
    now: datetime,
    *,
    keys: Collection[str] | None = None,
    kinds: Collection[AlertKind] | None = None,
) -> bool:
    """Close the open alerts with these keys or kinds. True if an alert closed."""
    statement = (
        update(ResourceAlert)
        .where(
            col(ResourceAlert.host_id) == LOCAL_HOST_ID,
            col(ResourceAlert.resolved_at).is_(None),
        )
        .values(resolved_at=now)
    )
    if keys is not None:
        statement = statement.where(col(ResourceAlert.alert_key).in_(keys))
    if kinds is not None:
        statement = statement.where(col(ResourceAlert.kind).in_(kinds))
    with Session(engine) as session:
        result = session.exec(statement)
        session.commit()
    return result.rowcount > 0


def save_alert(engine: Engine, row: ResourceAlert) -> int:
    """Save a new alert. Gives its id."""
    with Session(engine) as session:
        session.add(row)
        session.flush()
        assert row.id is not None  # noqa: S101
        alert_id = row.id
        session.commit()
        return alert_id


def raise_alert(engine: Engine, alert_id: int, row: ResourceAlert) -> int:
    """An open alert became worse: it gets the severity and the texts of `row`. Its start
    time stays. Gives its id.
    """
    with Session(engine) as session:
        session.exec(
            update(ResourceAlert)
            .where(col(ResourceAlert.id) == alert_id)
            .values(
                severity=row.severity,
                title=row.title,
                message=row.message,
                detail=row.detail,
                llm_used=False,
                notified_at=None,
            )
        )
        session.commit()
    return alert_id


def mark_alerts_notified(
    engine: Engine, alert_ids: Sequence[int], now: datetime
) -> None:
    with Session(engine) as session:
        session.exec(
            update(ResourceAlert)
            .where(col(ResourceAlert.id).in_(alert_ids))
            .values(notified_at=now)
        )
        session.commit()


def save_llm_lines(
    engine: Engine, alert_ids: Sequence[int], lines: Sequence[str]
) -> None:
    """Save the LLM line of each alert (the bell shows it)."""
    with Session(engine) as session:
        for alert_id, line in zip(alert_ids, lines, strict=True):
            session.exec(
                update(ResourceAlert)
                .where(col(ResourceAlert.id) == alert_id)
                .values(message=line, llm_used=True)
            )
        session.commit()


def save_impacts(engine: Engine, now: datetime) -> None:
    """Save the update check result of each new version of 60 minutes ago."""
    with Session(engine) as session:
        events = session.exec(
            select(Event).where(
                Event.kind == EventKind.VERSION_CHANGED,
                col(Event.impact_label).is_(None),
                col(Event.time) <= now - IMPACT_DELAY,
                col(Event.time) >= now - _IMPACT_MAX_AGE,
            )
        ).all()
        for event in events:
            result = impact(
                _hour_counts(session, event.container_id, event.time - HOUR),
                _hour_counts(session, event.container_id, event.time),
            )
            if result is not None:
                event.impact_label, event.impact_worse = result.label, result.worse
                session.add(event)
        session.commit()


def _hour_counts(session: Session, container_id: int, start: datetime) -> Counts | None:
    """The sum of the minute rows of the hour from `start`. None: no rows."""
    rows = session.exec(
        select_samples(LogSample, MetricTier.MINUTE, start, start + HOUR).where(
            LogSample.container_id == container_id
        )
    ).all()
    return Counts.total(sample_counts(row) for row in rows) if rows else None
