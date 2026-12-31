"""Load the inputs of the traffic and log alerts from the DB: the counts of the last 12
minutes, the normal (the 15-minute rows of the 24 hours before) and the top error type of
each running app.
"""

from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from sqlalchemy import Engine, func
from sqlmodel import Session, col, select

from wt.alerts.store import AlertState, load_alert_state
from wt.alerts.traffic import (
    CLOSE_MINUTES,
    TRAFFIC_KINDS,
    WINDOW_MINUTES,
    AppSettings,
    Extra,
    Normal,
    normal,
)
from wt.db.models import (
    ErrorSource,
    ErrorType,
    ErrorTypeCount,
    LogSample,
    MetricTier,
)
from wt.db.samples import MINUTE, QUARTER, minute_start, select_samples
from wt.docker.inventory import Inventory
from wt.logs.counts import Counts, sample_counts
from wt.logs.error_types import NEW_TYPE_AGE
from wt.logs.reader import FailedLogin

WINDOW = timedelta(minutes=WINDOW_MINUTES)
NORMAL_LOOKBACK = timedelta(hours=24)
# The LLM gets this many error types of an app.
TOP_ERROR_TYPES = 3


@dataclass(frozen=True)
class AppTraffic:
    """The alert inputs of one running app."""

    name: str
    app_label: str
    settings: AppSettings
    # The counts of the 10 minutes that end now, 1 and 2 minutes ago.
    windows: list[Counts]
    # The counts of each minute of the newest window.
    minutes: list[Counts]
    normal: Normal | None
    extra: Extra


@dataclass(frozen=True)
class _TopError:
    text: str
    first_seen: datetime
    count: int


@dataclass(frozen=True)
class TrafficSnapshot:
    apps: list[AppTraffic]
    alerts: AlertState


def load_traffic_snapshot(
    engine: Engine, inventory: Inventory, now: datetime
) -> TrafficSnapshot:
    """Load the inputs of the traffic and log alerts, and the alert state."""
    with Session(engine) as session:
        return TrafficSnapshot(
            apps=load_traffic(session, inventory, now),
            alerts=load_alert_state(session, TRAFFIC_KINDS, now),
        )


def load_traffic(
    session: Session, inventory: Inventory, now: datetime
) -> list[AppTraffic]:
    """The inputs of each running app that WT read in the last 12 minutes."""
    end = minute_start(now)
    rows = inventory.running_rows(session)
    minutes = _rows(
        session,
        list(rows),
        MetricTier.MINUTE,
        end - WINDOW - CLOSE_MINUTES * MINUTE,
        end,
    )
    quarters = _rows(
        session,
        list(rows),
        MetricTier.QUARTER,
        end - WINDOW - NORMAL_LOOKBACK,
        end - WINDOW - QUARTER + MINUTE,
    )
    tops = _top_errors(session, list(rows), end)
    apps: list[AppTraffic] = []
    for container_id, row in rows.items():
        recent = minutes.get(container_id)
        if not recent:
            continue
        windows = [
            Counts.total(
                counts
                for time, counts in recent
                if end - WINDOW - step * MINUTE <= time < end - step * MINUTE
            )
            for step in range(CLOSE_MINUTES)
        ]
        history = quarters.get(container_id, [])
        has_day = bool(history) and history[0][0] <= now - NEW_TYPE_AGE
        top = tops.get(container_id, [])
        new = [has_day and item.first_seen > now - NEW_TYPE_AGE for item in top]
        apps.append(
            AppTraffic(
                name=row.name,
                app_label=row.app_label,
                settings=AppSettings.from_row(row),
                windows=windows,
                minutes=[counts for time, counts in recent if time >= end - WINDOW],
                normal=normal(
                    Counts.total(counts for _, counts in history),
                    len(history) * 15,
                ),
                extra=Extra(
                    top_error=top[0].text if top else None,
                    top_error_new=bool(new) and new[0],
                    error_types=tuple(
                        _type_text(item, is_new)
                        for item, is_new in zip(top, new, strict=True)
                    ),
                ),
            )
        )
    return apps


def _rows(
    session: Session,
    container_ids: list[int],
    tier: MetricTier,
    start: datetime,
    end: datetime,
) -> dict[int, list[tuple[datetime, Counts]]]:
    """The counts of each container in [start, end), oldest first."""
    result: dict[int, list[tuple[datetime, Counts]]] = {}
    if not container_ids:
        return result
    for row in session.exec(
        select_samples(LogSample, tier, start, end).where(
            col(LogSample.container_id).in_(container_ids)
        )
    ):
        result.setdefault(row.container_id, []).append((row.time, sample_counts(row)))
    return result


def _top_errors(
    session: Session, container_ids: list[int], end: datetime
) -> dict[int, list[_TopError]]:
    """The top 3 log error types of each container, most lines first (then by text).
    WT counts the lines in the hours of the last 10 minutes.
    """
    start = end - WINDOW
    query = (
        select(
            ErrorType.container_id,
            ErrorType.text,
            ErrorType.first_seen,
            func.sum(ErrorTypeCount.count),
        )
        .join(ErrorTypeCount, col(ErrorTypeCount.error_type_id) == col(ErrorType.id))
        .where(
            ErrorType.source == ErrorSource.LOG,
            col(ErrorType.last_seen) >= start,
            col(ErrorTypeCount.time) >= start.replace(minute=0),
            col(ErrorType.container_id).in_(container_ids),
        )
        .group_by(col(ErrorType.id))
    )
    tops: dict[int, list[_TopError]] = {}
    for container_id, text, first_seen, count in session.exec(query):
        tops.setdefault(container_id, []).append(_TopError(text, first_seen, count))
    return {
        container_id: sorted(items, key=lambda item: (-item.count, item.text))[
            :TOP_ERROR_TYPES
        ]
        for container_id, items in tops.items()
    }


def _type_text(item: _TopError, is_new: bool) -> str:
    """For example: "disk full" (20 lines, new)."""
    lines = "line" if item.count == 1 else "lines"
    new = ", new" if is_new else ""
    return f'"{item.text}" ({item.count} {lines}{new})'


def with_failed_logins(extra: Extra, logins: list[FailedLogin]) -> Extra:
    """Add the client IP address with the most failed logins, and its top request."""
    if not logins:
        return extra
    client, _ = Counter(item.client_ip for item in logins).most_common(1)[0]
    request, _ = Counter(
        item.request for item in logins if item.client_ip == client
    ).most_common(1)[0]
    return replace(extra, top_client=client or None, top_request=request or None)
