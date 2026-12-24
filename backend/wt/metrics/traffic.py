"""The Traffic and Errors charts of a container, the top error types, and the markers of
the container charts (updates, crashes, down, restart loops and alerts).
"""

from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from typing import cast
from urllib.parse import quote, urlencode

from pydantic import BaseModel
from sqlalchemy import func
from sqlmodel import Session, col, select

from wt.db.models import (
    ErrorSource,
    ErrorType,
    ErrorTypeCount,
    LogSample,
)
from wt.logs.counts import percentile
from wt.metrics.history import (
    ChartOut,
    HistoryOut,
    RangeKey,
    SeriesOut,
    TimeSlots,
    build_history,
    container_markers,
)

MAX_ERROR_TYPES = 20
# An error type is "new" when WT first saw it in the last 24 hours, and WT has more than
# 24 hours of data of the container.
NEW_TYPE_AGE = timedelta(hours=24)
# "Show lines" opens the Logs page for the 10 minutes up to the last line of the type.
_SHOW_LINES_BEFORE = timedelta(minutes=10)


class ErrorTypeOut(BaseModel):
    text: str
    source: ErrorSource
    # The lines (or failed requests) in the range (max 7 days).
    count: int
    first_seen: datetime
    last_seen: datetime
    # First seen in the last 24 hours (when WT has more than 24 hours of data).
    new: bool
    # The Logs page for the time of the last lines.
    logs_path: str


class ErrorsOut(BaseModel):
    history: HistoryOut
    # The top 20 error types of the range, the most lines first.
    top: list[ErrorTypeOut]


def _rows(session: Session, container_id: int, slots: TimeSlots) -> list[LogSample]:
    return list(
        session.exec(
            select(LogSample)
            .where(
                LogSample.container_id == container_id,
                LogSample.tier == slots.tier,
                col(LogSample.time) >= slots.start,
                col(LogSample.time) < slots.end,
            )
            .order_by(col(LogSample.time))
        )
    )


def _series(
    slots: TimeSlots,
    rows: Sequence[LogSample],
    key: str,
    label: str,
    value: Callable[[LogSample], float | None],
) -> SeriesOut:
    values: list[float | None] = [None] * slots.count
    for row in rows:
        values[slots.index(row.time)] = value(row)
    return SeriesOut(key=key, label=label, values=values)


def _per_minute(slots: TimeSlots, count: int) -> float:
    return count / (slots.step / timedelta(minutes=1))


def traffic_history(
    session: Session, container_id: int, name: str, range_key: RangeKey
) -> HistoryOut:
    """The Traffic charts: requests by code group, server error %, p50 and p95, failed
    logins. No charts when the app has no requests in the range.
    """
    slots = TimeSlots(range_key)
    rows = [row for row in _rows(session, container_id, slots) if row.requests]
    markers = container_markers(session, container_id, name, slots)
    if not rows:
        return build_history(range_key, slots, True, [], markers)

    def per_minute(value: Callable[[LogSample], int]) -> Callable[[LogSample], float]:
        return lambda row: _per_minute(slots, value(row))

    charts = [
        ChartOut(
            key="requests",
            title="Requests",
            unit="per_minute",
            max=None,
            stacked=True,
            series=[
                _series(slots, rows, "2xx", "2xx", per_minute(lambda r: r.status_2xx)),
                _series(slots, rows, "3xx", "3xx", per_minute(lambda r: r.status_3xx)),
                _series(slots, rows, "4xx", "4xx", per_minute(lambda r: r.status_4xx)),
                _series(slots, rows, "5xx", "5xx", per_minute(lambda r: r.status_5xx)),
            ],
        ),
        ChartOut(
            key="server_errors",
            title="Server errors",
            unit="percent",
            max=100,
            series=[
                _series(
                    slots,
                    rows,
                    "server_errors",
                    "5xx",
                    lambda r: r.status_5xx / r.requests * 100,
                )
            ],
        ),
        ChartOut(
            key="response_time",
            title="Response time",
            unit="ms",
            max=None,
            series=[
                _series(
                    slots, rows, "p50", "p50", lambda r: percentile(r.durations, 0.5)
                ),
                _series(
                    slots, rows, "p95", "p95", lambda r: percentile(r.durations, 0.95)
                ),
            ],
        ),
        ChartOut(
            key="failed_logins",
            title="Failed logins",
            unit="per_minute",
            max=None,
            series=[
                _series(
                    slots,
                    rows,
                    "failed_logins",
                    "401/403",
                    per_minute(lambda r: r.failed_logins),
                )
            ],
        ),
    ]
    return build_history(range_key, slots, True, charts, markers)


def errors_history(
    session: Session, container_id: int, name: str, range_key: RangeKey, now: datetime
) -> ErrorsOut:
    """The chart of the error and warning lines, and the top 20 error types."""
    slots = TimeSlots(range_key)
    rows = _rows(session, container_id, slots)
    chart = ChartOut(
        key="log_lines",
        title="Error lines",
        unit="per_minute",
        max=None,
        series=[
            _series(
                slots, rows, "errors", "Errors", lambda r: _per_minute(slots, r.errors)
            ),
            _series(
                slots,
                rows,
                "warnings",
                "Warnings",
                lambda r: _per_minute(slots, r.warnings),
            ),
        ],
    )
    history = build_history(
        range_key,
        slots,
        bool(rows),
        [chart],
        container_markers(session, container_id, name, slots),
    )
    return ErrorsOut(
        history=history, top=top_error_types(session, container_id, name, slots, now)
    )


def top_error_types(
    session: Session, container_id: int, name: str, slots: TimeSlots, now: datetime
) -> list[ErrorTypeOut]:
    """The top 20 error types of a container in the range of `slots`, most first."""
    # None: no rows.
    oldest = cast(
        "datetime | None",
        session.exec(
            select(func.min(LogSample.time)).where(
                LogSample.container_id == container_id
            )
        ).one(),
    )
    has_day = oldest is not None and oldest <= now - NEW_TYPE_AGE
    total = func.sum(ErrorTypeCount.count)
    query = (
        select(ErrorType, total)
        .join(ErrorTypeCount, col(ErrorTypeCount.error_type_id) == col(ErrorType.id))
        .where(
            ErrorType.container_id == container_id,
            col(ErrorTypeCount.time) >= slots.start.replace(minute=0),
        )
        .group_by(col(ErrorType.id))
        .order_by(total.desc(), col(ErrorType.text))
        .limit(MAX_ERROR_TYPES)
    )
    return [
        ErrorTypeOut(
            text=item.text,
            source=item.source,
            count=count,
            first_seen=item.first_seen,
            last_seen=item.last_seen,
            new=has_day and item.first_seen > now - NEW_TYPE_AGE,
            logs_path=_logs_path(name, item.last_seen),
        )
        for item, count in session.exec(query)
    ]


def _iso(time: datetime) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ")


def _logs_path(name: str, last_seen: datetime) -> str:
    query = urlencode(
        {
            "since": _iso(last_seen - _SHOW_LINES_BEFORE),
            "until": _iso(last_seen + timedelta(minutes=1)),
        }
    )
    return f"/containers/{quote(name, safe='')}/logs?{query}"
