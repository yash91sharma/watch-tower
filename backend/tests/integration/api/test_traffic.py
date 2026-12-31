"""Tests for GET /api/metrics/containers/{name}/traffic and /errors, and the markers of
the container charts.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlmodel import Session

from tests.factories import make_info
from wt.clock import FakeClock
from wt.context import AppContext
from wt.db import LOCAL_HOST_ID, find_container
from wt.db.models import (
    AlertKind,
    AlertTrigger,
    ErrorSource,
    ErrorType,
    ErrorTypeCount,
    Event,
    EventKind,
    LogSample,
    MetricTier,
    ResourceAlert,
    Severity,
)

pytestmark = pytest.mark.anyio

# 2026-01-31 12:07:30 UTC. The last full minute starts at 12:06.
NOW = datetime(2026, 1, 31, 12, 7, 30, tzinfo=UTC)
END = NOW.replace(second=0)


@pytest.fixture
async def ctx(app: FastAPI, clock: FakeClock) -> AppContext:
    context: AppContext = app.state.ctx
    await context.inventory.update(make_info("web", project="site"))
    clock.set(NOW)
    return context


def web_id(ctx: AppContext) -> int:
    with Session(ctx.engine) as session:
        row = find_container(session, "web")
        assert row is not None
        assert row.id is not None
        return row.id


def add(ctx: AppContext, *rows: object) -> None:
    with Session(ctx.engine) as session:
        session.add_all(rows)
        session.commit()


def sample(
    ctx: AppContext, tier: MetricTier, time: datetime, **values: Any
) -> LogSample:
    return LogSample(container_id=web_id(ctx), tier=tier, time=time, **values)


async def get(client: httpx.AsyncClient, path: str) -> dict[str, Any]:
    response = await client.get(path)
    assert response.status_code == 200, response.text
    return response.json()


def chart(body: dict[str, Any], key: str) -> dict[str, Any]:
    return next(item for item in body["charts"] if item["key"] == key)


def values(body: dict[str, Any], key: str, series: int = 0) -> list[float | None]:
    return chart(body, key)["series"][series]["values"]


async def test_traffic_charts_of_the_last_hour(
    user_client: httpx.AsyncClient, ctx: AppContext
) -> None:
    add(
        ctx,
        sample(
            ctx,
            MetricTier.MINUTE,
            END - timedelta(minutes=1),
            requests=10,
            status_2xx=6,
            status_3xx=1,
            status_4xx=1,
            status_5xx=2,
            failed_logins=1,
            durations=[9, 0, 0, 0, 1, 0, 0],
        ),
    )

    body = await get(user_client, "/api/metrics/containers/web/traffic?range=1h")

    assert [item["key"] for item in body["charts"]] == [
        "requests",
        "server_errors",
        "response_time",
        "failed_logins",
    ]
    requests = chart(body, "requests")
    assert (requests["unit"], requests["stacked"]) == ("per_minute", True)
    assert [item["label"] for item in requests["series"]] == [
        "2xx",
        "3xx",
        "4xx",
        "5xx",
    ]
    assert [item["values"][-1] for item in requests["series"]] == [6, 1, 1, 2]
    assert values(body, "requests")[-2] is None
    assert chart(body, "server_errors")["unit"] == "percent"
    assert values(body, "server_errors")[-1] == 20
    assert chart(body, "response_time")["unit"] == "ms"
    assert [item["label"] for item in chart(body, "response_time")["series"]] == [
        "p50",
        "p95",
    ]
    assert values(body, "response_time", 0)[-1] == pytest.approx(100 * 5 / 9)
    assert values(body, "response_time", 1)[-1] == pytest.approx(1000 + 0.5 * 1500)
    assert values(body, "failed_logins")[-1] == 1
    assert body["empty_label"] is None


async def test_traffic_of_15_minute_rows_is_per_minute(
    user_client: httpx.AsyncClient, ctx: AppContext
) -> None:
    quarter = END.replace(minute=0) - timedelta(minutes=15)
    add(
        ctx,
        sample(ctx, MetricTier.QUARTER, quarter, requests=30, status_2xx=30),
    )

    body = await get(user_client, "/api/metrics/containers/web/traffic?range=7d")

    assert values(body, "requests")[-1] == 2


async def test_no_traffic_charts_when_the_app_has_no_requests(
    user_client: httpx.AsyncClient, ctx: AppContext
) -> None:
    add(ctx, sample(ctx, MetricTier.MINUTE, END - timedelta(minutes=1), lines=5))

    body = await get(user_client, "/api/metrics/containers/web/traffic?range=1h")

    assert body["charts"] == []


async def test_errors_chart_and_top_error_types(
    user_client: httpx.AsyncClient, ctx: AppContext
) -> None:
    container_id = web_id(ctx)
    add(
        ctx,
        sample(
            ctx,
            MetricTier.MINUTE,
            END - timedelta(minutes=1),
            lines=50,
            errors=4,
            warnings=2,
        ),
        # WT has more than 24 hours of data: "new" types get the label.
        sample(ctx, MetricTier.HOUR, END - timedelta(days=3)),
    )
    hour = END.replace(minute=0)
    with Session(ctx.engine) as session:
        for text, source, first_seen, count in [
            (
                "connect to <*> refused",
                ErrorSource.LOG,
                END - timedelta(hours=2),
                9,
            ),
            ("GET /api/<*> → 502", ErrorSource.REQUEST, END - timedelta(days=3), 3),
        ]:
            item = ErrorType(
                container_id=container_id,
                source=source,
                key=text,
                text=text,
                first_seen=first_seen,
                last_seen=END - timedelta(minutes=1),
            )
            session.add(item)
            session.flush()
            assert item.id is not None
            session.add(ErrorTypeCount(error_type_id=item.id, time=hour, count=count))
            session.add(
                ErrorTypeCount(
                    error_type_id=item.id, time=hour - timedelta(days=2), count=100
                )
            )
        session.commit()

    body = await get(user_client, "/api/metrics/containers/web/errors?range=24h")

    errors = chart(body["history"], "log_lines")
    assert errors["unit"] == "per_minute"
    assert [item["label"] for item in errors["series"]] == ["Errors", "Warnings"]
    assert [item["values"][-1] for item in errors["series"]] == [4, 2]
    top = body["top"]
    assert [item["text"] for item in top] == [
        "connect to <*> refused",
        "GET /api/<*> → 502",
    ]
    first = top[0]
    assert (first["count"], first["source"], first["new"]) == (9, "log", True)
    assert top[1]["new"] is False
    assert first["logs_path"] == (
        "/containers/web/logs?since=2026-01-31T11%3A56%3A00Z"
        "&until=2026-01-31T12%3A07%3A00Z"
    )


async def test_markers_on_the_container_charts(
    user_client: httpx.AsyncClient, ctx: AppContext
) -> None:
    container_id = web_id(ctx)
    add(
        ctx,
        Event(
            container_id=container_id,
            kind=EventKind.VERSION_CHANGED,
            time=END - timedelta(minutes=30),
            detail="1.8.2 → 1.9.0",
            impact_label="Errors 0.2% → 4.1%",
            impact_worse=True,
        ),
        # An update with no versions and no result yet.
        Event(
            container_id=container_id,
            kind=EventKind.VERSION_CHANGED,
            time=END - timedelta(minutes=25),
        ),
        Event(
            container_id=container_id,
            kind=EventKind.CRASHED,
            time=END - timedelta(minutes=20),
        ),
        Event(
            container_id=container_id,
            kind=EventKind.OUT_OF_MEMORY,
            time=END - timedelta(minutes=15),
        ),
        Event(
            container_id=container_id,
            kind=EventKind.UP,
            time=END - timedelta(minutes=10),
        ),
        # Out of the range.
        Event(
            container_id=container_id,
            kind=EventKind.DOWN,
            time=END - timedelta(hours=3),
        ),
        ResourceAlert(
            host_id=LOCAL_HOST_ID,
            alert_key="container:errors:web",
            kind=AlertKind.CONTAINER_ERRORS,
            severity=Severity.NORMAL,
            trigger=AlertTrigger.THRESHOLD,
            container_name="web",
            title="web: requests fail",
            message="m",
            detail="d",
            started_at=END - timedelta(minutes=5),
        ),
    )

    for route in ("history", "traffic"):
        body = await get(user_client, f"/api/metrics/containers/web/{route}?range=1h")
        assert body["markers"] == [
            {
                "time": int((END - timedelta(minutes=30)).timestamp()),
                "kind": "update",
                "label": "Updated 1.8.2 → 1.9.0. Errors 0.2% → 4.1%",
                "worse": True,
            },
            {
                "time": int((END - timedelta(minutes=25)).timestamp()),
                "kind": "update",
                "label": "Updated",
                "worse": False,
            },
            {
                "time": int((END - timedelta(minutes=20)).timestamp()),
                "kind": "crash",
                "label": "Crashed",
                "worse": False,
            },
            {
                "time": int((END - timedelta(minutes=15)).timestamp()),
                "kind": "out_of_memory",
                "label": "Out of memory",
                "worse": False,
            },
            {
                "time": int((END - timedelta(minutes=5)).timestamp()),
                "kind": "alert",
                "label": "web: requests fail",
                "worse": False,
            },
        ]


async def test_traffic_and_errors_of_an_unknown_container_are_404(
    user_client: httpx.AsyncClient, ctx: AppContext
) -> None:
    for route in ("traffic", "errors"):
        response = await user_client.get(
            f"/api/metrics/containers/nope/{route}?range=1h"
        )
        assert response.status_code == 404
