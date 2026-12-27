"""Tests for the traffic parts of GET /api/metrics/overview (the tiles, the least used
apps and the Requests and Errors tabs) and of GET /api/containers (the Traffic column).
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import event
from sqlmodel import Session

from tests.factories import make_info
from wt.clock import FakeClock
from wt.context import AppContext
from wt.db import LOCAL_HOST_ID, find_container
from wt.db.models import (
    AlertKind,
    AlertTrigger,
    LogSample,
    MetricTier,
    ResourceAlert,
    Severity,
)

pytestmark = pytest.mark.anyio

NOW = datetime(2026, 1, 31, 12, 7, 30, tzinfo=UTC)
END = NOW.replace(second=0)


@pytest.fixture
async def ctx(app: FastAPI, clock: FakeClock) -> AppContext:
    context: AppContext = app.state.ctx
    for info in (
        make_info("photos-server", project="photos"),
        make_info("photos-db", project="photos"),
        make_info("wiki"),
        make_info("docs"),
    ):
        await context.inventory.update(info)
    clock.set(NOW)
    return context


def add(
    ctx: AppContext, name: str, tier: MetricTier, time: datetime, **values: Any
) -> None:
    with Session(ctx.engine) as session:
        row = find_container(session, name)
        assert row is not None
        assert row.id is not None
        session.add(LogSample(container_id=row.id, tier=tier, time=time, **values))
        session.commit()


async def get(client: httpx.AsyncClient, path: str) -> Any:
    response = await client.get(path)
    assert response.status_code == 200, response.text
    return response.json()


def add_traffic(ctx: AppContext) -> None:
    quarter = END.replace(minute=0) - timedelta(minutes=15)
    add(
        ctx,
        "photos-server",
        MetricTier.QUARTER,
        quarter,
        requests=8000,
        status_2xx=7900,
        status_5xx=100,
        errors=4,
        durations=[7000, 1000, 0, 0, 0, 0, 0],
    )
    add(
        ctx,
        "wiki",
        MetricTier.QUARTER,
        quarter,
        requests=100,
        status_2xx=90,
        status_5xx=10,
        errors=900,
        durations=[0, 0, 0, 0, 100, 0, 0],
    )
    for name, requests in (("photos-server", 500), ("wiki", 40), ("docs", 3)):
        add(
            ctx,
            name,
            MetricTier.HOUR,
            END.replace(minute=0) - timedelta(days=2),
            requests=requests,
        )
    add(
        ctx,
        "photos-server",
        MetricTier.MINUTE,
        END - timedelta(minutes=1),
        requests=1200,
        status_5xx=2,
        errors=3,
    )
    add(
        ctx,
        "wiki",
        MetricTier.MINUTE,
        END - timedelta(minutes=2),
        requests=30,
        errors=40,
    )


async def test_the_overview_has_the_traffic_tiles(
    user_client: httpx.AsyncClient, ctx: AppContext
) -> None:
    add_traffic(ctx)

    body = await get(user_client, "/api/metrics/overview")

    traffic = body["traffic"]
    assert traffic["title"] == "Traffic (24 h)"
    tiles = {tile["key"]: tile for tile in traffic["tiles"]}
    assert list(tiles) == ["requests", "server_errors", "slowest", "error_lines"]
    assert (tiles["requests"]["label"], tiles["requests"]["value_label"]) == (
        "Requests",
        "8,100",
    )
    assert tiles["requests"]["app_label"] == "photos: 8,000"
    assert tiles["requests"]["path"] == "/apps?group=photos"
    assert tiles["server_errors"]["value_label"] == "1.4%"
    assert tiles["server_errors"]["app_label"] == "wiki: 10.0%"
    assert tiles["server_errors"]["path"] == "/containers/wiki"
    assert tiles["slowest"]["label"] == "Slowest app (p95)"
    assert (tiles["slowest"]["value_label"], tiles["slowest"]["app_label"]) == (
        "2.4 s",
        "wiki",
    )
    assert tiles["error_lines"]["value_label"] == "904"
    assert tiles["error_lines"]["app_label"] == "wiki: 900"
    assert traffic["least_used_label"] == (
        "Least used in 30 days: docs (3 requests), wiki (40)"
    )


async def test_only_the_24_hour_query_reads_the_response_times(
    user_client: httpx.AsyncClient, ctx: AppContext
) -> None:
    """The response times are JSON, which is slow to read for the rows of 30 days. The UI
    gets the overview after each poll.
    """
    add_traffic(ctx)
    statements: list[str] = []

    def on_execute(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        statements.append(statement)

    event.listen(ctx.engine, "before_cursor_execute", on_execute)
    try:
        await get(user_client, "/api/metrics/overview")
    finally:
        event.remove(ctx.engine, "before_cursor_execute", on_execute)

    sums = [item for item in statements if "sum(log_sample.requests)" in item]
    assert ["json_extract" in item for item in sums] == [True, False, False]


async def test_the_overview_has_the_requests_and_errors_tabs(
    user_client: httpx.AsyncClient, ctx: AppContext
) -> None:
    add_traffic(ctx)

    breakdown = (await get(user_client, "/api/metrics/overview"))["breakdown"]

    assert [(item["label"], item["value_label"]) for item in breakdown["requests"]] == [
        ("photos", "1,200"),
        ("wiki", "30"),
    ]
    assert [(item["label"], item["value_label"]) for item in breakdown["errors"]] == [
        ("wiki", "40"),
        ("photos", "5"),
    ]


async def test_no_traffic_part_with_no_data(
    user_client: httpx.AsyncClient, ctx: AppContext
) -> None:
    body = await get(user_client, "/api/metrics/overview")

    assert body["traffic"] is None
    assert (body["breakdown"]["requests"], body["breakdown"]["errors"]) == ([], [])


async def test_the_apps_table_has_the_traffic_of_the_last_hour(
    user_client: httpx.AsyncClient, ctx: AppContext
) -> None:
    for minute in range(1, 61):
        add(
            ctx,
            "photos-server",
            MetricTier.MINUTE,
            END - timedelta(minutes=minute),
            requests=12,
            status_5xx=1 if minute <= 3 else 0,
        )
    add(ctx, "docs", MetricTier.MINUTE, END - timedelta(minutes=5), requests=6)
    with Session(ctx.engine) as session:
        session.add(
            ResourceAlert(
                host_id=LOCAL_HOST_ID,
                alert_key="container:log_errors:wiki",
                kind=AlertKind.CONTAINER_LOG_ERRORS,
                severity=Severity.NORMAL,
                trigger=AlertTrigger.THRESHOLD,
                container_name="wiki",
                title="wiki: many error lines",
                message="m",
                detail="d",
                started_at=NOW,
            )
        )
        session.commit()

    groups = await get(user_client, "/api/containers")

    traffic = {
        item["name"]: item["traffic"]
        for group in groups
        for item in group["containers"]
    }
    photos = traffic["photos-server"]
    assert (photos["label"], photos["short_label"], photos["alert"]) == (
        "12/min · 0.4%",
        "12/min",
        False,
    )
    assert len(photos["requests"]) == 60
    assert photos["requests"][-1] == 12
    assert traffic["docs"]["label"] == "0.1/min · 0.0%"
    assert traffic["docs"]["requests"][-5] == 6
    assert traffic["docs"]["requests"][-1] is None
    # An open log alert with no requests.
    assert traffic["wiki"] == {
        "label": "-",
        "short_label": "-",
        "alert": True,
        "requests": [None] * 60,
    }
    assert traffic["photos-db"] is None


async def test_the_tiles_with_only_error_lines(
    user_client: httpx.AsyncClient, ctx: AppContext
) -> None:
    quarter = END.replace(minute=0) - timedelta(minutes=15)
    add(ctx, "wiki", MetricTier.QUARTER, quarter, errors=7)

    traffic = (await get(user_client, "/api/metrics/overview"))["traffic"]

    tiles = {tile["key"]: tile for tile in traffic["tiles"]}
    assert (tiles["requests"]["value_label"], tiles["requests"]["app_label"]) == (
        "0",
        None,
    )
    assert tiles["server_errors"]["value_label"] == "-"
    assert (tiles["slowest"]["value_label"], tiles["slowest"]["path"]) == ("-", None)
    assert tiles["error_lines"]["app_label"] == "wiki: 7"
    assert traffic["least_used_label"] is None


async def test_the_error_lines_tile_with_no_error_lines(
    user_client: httpx.AsyncClient, ctx: AppContext
) -> None:
    quarter = END.replace(minute=0) - timedelta(minutes=15)
    add(ctx, "wiki", MetricTier.QUARTER, quarter, requests=7)

    traffic = (await get(user_client, "/api/metrics/overview"))["traffic"]

    tiles = {tile["key"]: tile for tile in traffic["tiles"]}
    assert tiles["error_lines"]["value_label"] == "0"
    assert (tiles["error_lines"]["app_label"], tiles["error_lines"]["path"]) == (
        None,
        None,
    )
