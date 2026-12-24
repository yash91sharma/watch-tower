"""Load the inputs of the traffic and log alerts from the DB: the counts of the last 12
minutes, the normal (the 15-minute rows of the 24 hours before) and the top error type of
each running app.
"""

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func
from sqlmodel import Session, col, select

from wt.alerts.traffic import (
    CLOSE_MINUTES,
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
from wt.docker.inventory import Inventory
from wt.logs.counts import Counts, sample_counts
from wt.logs.reader import FailedLogin

WINDOW = timedelta(minutes=WINDOW_MINUTES)
_MINUTE = timedelta(minutes=1)
NORMAL_LOOKBACK = timedelta(hours=24)
_QUARTER = timedelta(minutes=15)
# An error type is "new" when WT first saw it in the last 24 hours, and WT has more than
# 24 hours of data.
NEW_TYPE_AGE = timedelta(hours=24)


@dataclass(frozen=True)
class AppTraffic:
    """The alert inputs of one running app."""

    name: str
    app_label: str
    settings: AppSettings
    # The counts of the 10 minutes that end now, 1 and 2 minutes ago.
    windows: list[Counts]
    normal: Normal | None
    extra: Extra


@dataclass(frozen=True)
class _TopError:
    text: str
    first_seen: datetime
    count: int


def load_traffic(
    session: Session, inventory: Inventory, now: datetime
) -> list[AppTraffic]:
    """The inputs of each running app that WT read in the last 12 minutes."""
    end = now.replace(second=0, microsecond=0)
    rows = {
        row.id: row
        for row, live in inventory.live_rows(session)
        if live.state == "running" and row.id is not None
    }
    minutes = _rows(
        session,
        list(rows),
        MetricTier.MINUTE,
        end - WINDOW - CLOSE_MINUTES * _MINUTE,
        end,
    )
    quarters = _rows(
        session,
        list(rows),
        MetricTier.QUARTER,
        end - WINDOW - NORMAL_LOOKBACK,
        end - WINDOW - _QUARTER + _MINUTE,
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
                if end - WINDOW - step * _MINUTE <= time < end - step * _MINUTE
            )
            for step in range(CLOSE_MINUTES)
        ]
        history = quarters.get(container_id, [])
        has_day = bool(history) and history[0][0] <= now - NEW_TYPE_AGE
        top = tops.get(container_id)
        apps.append(
            AppTraffic(
                name=row.name,
                app_label=row.compose_project or row.name,
                settings=AppSettings.from_row(row),
                windows=windows,
                normal=normal(
                    Counts.total(counts for _, counts in history),
                    len(history) * 15,
                ),
                extra=Extra(
                    top_error=top.text if top else None,
                    top_error_new=top is not None
                    and has_day
                    and top.first_seen > now - NEW_TYPE_AGE,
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
        select(LogSample)
        .where(
            LogSample.tier == tier,
            col(LogSample.time) >= start,
            col(LogSample.time) < end,
            col(LogSample.container_id).in_(container_ids),
        )
        .order_by(col(LogSample.time))
    ):
        result.setdefault(row.container_id, []).append((row.time, sample_counts(row)))
    return result


def _top_errors(
    session: Session, container_ids: list[int], end: datetime
) -> dict[int, _TopError]:
    """The log error type with the most lines in the hours of the last 10 minutes."""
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
    tops: dict[int, _TopError] = {}
    for container_id, text, first_seen, count in session.exec(query):
        best = tops.get(container_id)
        if best is None or (count, best.text) > (best.count, text):
            tops[container_id] = _TopError(text, first_seen, count)
    return tops


def with_failed_logins(extra: Extra, logins: list[FailedLogin]) -> Extra:
    """Add the client IP address with the most failed logins, and its top request."""
    if not logins:
        return extra
    client, _ = Counter(item.client_ip for item in logins).most_common(1)[0]
    request, _ = Counter(
        item.request for item in logins if item.client_ip == client
    ).most_common(1)[0]
    return Extra(
        top_error=extra.top_error,
        top_error_new=extra.top_error_new,
        top_client=client or None,
        top_request=request or None,
    )
