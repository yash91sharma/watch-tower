"""Tests for GET /api/containers/{name}/logs (SSE) with FakeDocker."""

import asyncio
import json
from collections.abc import AsyncGenerator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.responses import StreamingResponse

from tests.factories import make_info
from tests.fake_docker import FakeDocker
from tests.integration.api.asgi_stream import lose_client, open_stream
from tests.wait import wait_until
from wt.auth import sessions
from wt.bus import Topic
from wt.clock import FakeClock
from wt.context import AppContext
from wt.docker.logs import LogLine, Stream

pytestmark = pytest.mark.anyio


def line(second: int, stream: Stream = "stdout") -> LogLine:
    time = datetime(2026, 1, 1, 0, 0, second, tzinfo=UTC)
    return LogLine(time, stream, f"line {second}")


@pytest.fixture
async def fake(app: FastAPI) -> FakeDocker:
    ctx: AppContext = app.state.ctx
    docker = FakeDocker()
    docker.add(make_info())
    docker.log_lines["web"] = [line(0), line(1, "stderr"), line(2), line(3)]
    app.state.ctx = replace(ctx, docker_factory=lambda: docker)
    await ctx.inventory.update(docker.containers["id-web"])
    await ctx.inventory.update(
        make_info("secret", "app:1", docker_id="id-x", excluded=True)
    )
    return docker


def events(text: str) -> list[dict[str, Any]]:
    return [
        json.loads(chunk.removeprefix("data: "))
        for chunk in text.strip().split("\n\n")
        if chunk
    ]


async def test_tail_and_stream_fields(
    fake: FakeDocker, user_client: httpx.AsyncClient
) -> None:
    response = await user_client.get("/api/containers/web/logs?tail=2&follow=false")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert events(response.text) == [
        {
            "time": "2026-01-01T00:00:02Z",
            "stream": "stdout",
            "level": None,
            "group": "Other",
            "message": "line 2",
            "fields": {},
            "summary": "",
            "text": "line 2",
            "continues": False,
        },
        {
            "time": "2026-01-01T00:00:03Z",
            "stream": "stdout",
            "level": None,
            "group": "Other",
            "message": "line 3",
            "fields": {},
            "summary": "",
            "text": "line 3",
            "continues": False,
        },
    ]
    assert fake.closed is True


async def test_default_tail_and_since(
    fake: FakeDocker, user_client: httpx.AsyncClient
) -> None:
    all_lines = events(
        (await user_client.get("/api/containers/web/logs?follow=false")).text
    )
    since = events(
        (
            await user_client.get(
                "/api/containers/web/logs?follow=false&since=2026-01-01T00:00:02Z"
            )
        ).text
    )

    assert [item["text"] for item in all_lines] == [
        "line 0",
        "line 1",
        "line 2",
        "line 3",
    ]
    assert all_lines[1]["stream"] == "stderr"
    assert [item["text"] for item in since] == ["line 2", "line 3"]


async def test_each_line_has_its_level(
    fake: FakeDocker, user_client: httpx.AsyncClient
) -> None:
    time = datetime(2026, 1, 1, 0, 0, 5, tzinfo=UTC)
    fake.log_lines["web"] = [
        LogLine(time, "stdout", "ERROR: db down"),
        LogLine(time, "stderr", '{"level": "warn", "msg": "slow"}'),
        LogLine(time, "stderr", "no level here"),
    ]

    response = await user_client.get("/api/containers/web/logs?follow=false")

    lines = events(response.text)
    assert [item["level"] for item in lines] == ["error", "warn", None]
    assert [item["group"] for item in lines] == ["Error", "Warning", "Other"]
    assert [item["message"] for item in lines] == ["db down", "slow", "no level here"]


async def test_the_lines_of_a_stack_trace_continue_the_error(
    fake: FakeDocker, user_client: httpx.AsyncClient
) -> None:
    time = datetime(2026, 1, 1, 0, 0, 5, tzinfo=UTC)
    fake.log_lines["web"] = [
        LogLine(time, "stderr", "ERROR: db down"),
        LogLine(time, "stderr", "    at run (job.js:41)"),
        LogLine(time, "stderr", "INFO: next"),
    ]

    response = await user_client.get("/api/containers/web/logs?follow=false")

    lines = events(response.text)
    assert [item["continues"] for item in lines] == [False, True, False]
    assert [item["group"] for item in lines] == ["Error", "Error", "Info"]


async def test_until_gives_the_lines_up_to_that_time(
    fake: FakeDocker, user_client: httpx.AsyncClient
) -> None:
    response = await user_client.get(
        "/api/containers/web/logs?follow=false"
        "&since=2026-01-01T00:00:01Z&until=2026-01-01T00:00:02Z"
    )

    assert [item["text"] for item in events(response.text)] == ["line 1", "line 2"]


@pytest.mark.parametrize("tail", ["-1", "10001", "x"])
async def test_bad_tail_gives_422(
    fake: FakeDocker, user_client: httpx.AsyncClient, tail: str
) -> None:
    response = await user_client.get(f"/api/containers/web/logs?tail={tail}")

    assert response.status_code == 422


@pytest.mark.parametrize("name", ["nope", "secret"])
async def test_unknown_or_excluded_gives_404(
    fake: FakeDocker, user_client: httpx.AsyncClient, name: str
) -> None:
    response = await user_client.get(f"/api/containers/{name}/logs?follow=false")

    assert response.status_code == 404


async def test_disconnect_stops_the_docker_stream(
    app: FastAPI, fake: FakeDocker
) -> None:
    ctx: AppContext = app.state.ctx
    browser = sessions.new_browser_token()
    tab, _ = sessions.create_session(ctx.engine, browser)
    cookie = f"{sessions.BROWSER_COOKIE}={browser}"

    async with open_stream(
        app, "/api/containers/web/logs", cookie, f"Bearer {tab}"
    ) as stream:
        assert "line 0" in await stream.next_chunk()
        assert fake.closed is False

    await wait_until(lambda: fake.closed)


async def test_download_has_all_lines_and_headers(
    fake: FakeDocker, user_client: httpx.AsyncClient, clock: FakeClock
) -> None:
    fake.log_lines["web"].append(LogLine(None, "stdout", "no time"))

    response = await user_client.get("/api/containers/web/logs.txt")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert (
        response.headers["content-disposition"]
        == 'attachment; filename="web-2026-01-01.log"'
    )
    assert response.text.splitlines() == [
        "2026-01-01T00:00:00Z stdout line 0",
        "2026-01-01T00:00:01Z stderr line 1",
        "2026-01-01T00:00:02Z stdout line 2",
        "2026-01-01T00:00:03Z stdout line 3",
        "- stdout no time",
    ]
    assert fake.closed is True


@pytest.mark.parametrize("name", ["nope", "secret"])
async def test_download_of_unknown_or_excluded_gives_404(
    fake: FakeDocker, user_client: httpx.AsyncClient, name: str
) -> None:
    assert (
        await user_client.get(f"/api/containers/{name}/logs.txt")
    ).status_code == 404


async def test_gone_container_gives_404(
    app: FastAPI, fake: FakeDocker, user_client: httpx.AsyncClient
) -> None:
    ctx: AppContext = app.state.ctx
    ctx.inventory.remove("web", "id-web")

    response = await user_client.get("/api/containers/web/logs?follow=false")

    assert response.status_code == 404


async def test_docker_error_gives_an_error_event(
    fake: FakeDocker, user_client: httpx.AsyncClient
) -> None:
    fake.fail = True

    response = await user_client.get("/api/containers/web/logs?follow=false")

    assert response.status_code == 200
    assert response.text.startswith("event: error\ndata: ")
    assert "Docker is not there" in response.text
    assert fake.closed is True


async def test_a_stopped_container_stream_stays_open_until_the_container_changes(
    app: FastAPI, fake: FakeDocker
) -> None:
    # Docker ends the follow stream of a stopped container at once. If WT ends the SSE
    # too, the page connects again every 3 s and gets the same tail each time.
    ctx: AppContext = app.state.ctx
    stopped = make_info(state="exited")
    fake.add(stopped)
    await ctx.inventory.update(stopped)
    browser = sessions.new_browser_token()
    tab, _ = sessions.create_session(ctx.engine, browser)

    async with open_stream(
        app,
        "/api/containers/web/logs",
        f"{sessions.BROWSER_COOKIE}={browser}",
        f"Bearer {tab}",
    ) as stream:
        for second in range(4):
            assert f"line {second}" in await stream.next_chunk()
        ctx.bus.publish(Topic.CONTAINER, {"name": "other"})
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(stream.closed.wait(), 0.2)

        # The container changed (for example it started): end the stream, so that the
        # page connects again and gets the new log.
        ctx.bus.publish(Topic.CONTAINER, {"name": "web"})
        await asyncio.wait_for(stream.closed.wait(), 2)

    assert fake.closed is True


async def test_logout_closes_only_the_revoked_log_stream(
    app: FastAPI, fake: FakeDocker, client: httpx.AsyncClient
) -> None:
    ctx: AppContext = app.state.ctx
    browser = sessions.new_browser_token()
    tab, _ = sessions.create_session(ctx.engine, browser)
    other, _ = sessions.create_session(ctx.engine, browser)
    cookie = f"{sessions.BROWSER_COOKIE}={browser}"

    async with open_stream(
        app, "/api/containers/web/logs", cookie, f"Bearer {tab}"
    ) as stream:
        assert "line 0" in await stream.next_chunk()

        client.cookies.set(sessions.BROWSER_COOKIE, browser)
        assert (
            await client.post(
                "/api/auth/logout", headers={"Authorization": f"Bearer {other}"}
            )
        ).status_code == 204
        assert not stream.closed.is_set()

        assert (
            await client.post(
                "/api/auth/logout", headers={"Authorization": f"Bearer {tab}"}
            )
        ).status_code == 204
        await asyncio.wait_for(stream.closed.wait(), timeout=2)

    assert fake.closed is True


async def test_deleted_session_closes_log_stream_on_check(
    app: FastAPI, fake: FakeDocker, clock: FakeClock
) -> None:
    ctx: AppContext = app.state.ctx
    browser = sessions.new_browser_token()
    tab, _ = sessions.create_session(ctx.engine, browser)
    cookie = f"{sessions.BROWSER_COOKIE}={browser}"

    async with open_stream(
        app, "/api/containers/web/logs", cookie, f"Bearer {tab}"
    ) as stream:
        for _ in range(4):
            await stream.next_chunk()
        sessions.delete_session(ctx.engine, browser, tab)

        await asyncio.wait_for(stream.closed.wait(), timeout=2)

    assert fake.closed is True


async def test_log_stream_keeps_running_while_session_stays_valid(
    app: FastAPI, fake: FakeDocker, clock: FakeClock
) -> None:
    gate = asyncio.Event()
    tick_count = 0
    tick_done = asyncio.Event()
    original_sleep = clock.sleep

    async def gated_sleep(seconds: float) -> None:
        nonlocal tick_count
        await gate.wait()
        gate.clear()
        await original_sleep(seconds)
        tick_count += 1
        tick_done.set()

    clock.sleep = gated_sleep  # type: ignore[method-assign]
    ctx: AppContext = app.state.ctx
    browser = sessions.new_browser_token()
    tab, _ = sessions.create_session(ctx.engine, browser)
    cookie = f"{sessions.BROWSER_COOKIE}={browser}"

    async with open_stream(
        app, "/api/containers/web/logs", cookie, f"Bearer {tab}"
    ) as stream:
        for _ in range(4):
            await stream.next_chunk()
        # First 15-second tick: session is still valid, so the stream stays open.
        gate.set()
        await asyncio.wait_for(tick_done.wait(), timeout=2)
        await asyncio.sleep(0.01)  # noqa: TID251  (let session_is_valid return)
        assert tick_count == 1
        assert not stream.closed.is_set()

        # Advance past the 5-minute idle timeout: the next tick closes the stream.
        clock.advance(300)
        gate.set()
        await asyncio.wait_for(stream.closed.wait(), timeout=2)


async def test_too_many_log_streams_gives_429(
    app: FastAPI, fake: FakeDocker, user_client: httpx.AsyncClient
) -> None:
    from wt.api.logs import MAX_LOG_STREAMS

    ctx: AppContext = app.state.ctx
    ctx.active_log_streams.update(object() for _ in range(MAX_LOG_STREAMS))
    try:
        response = await user_client.get("/api/containers/web/logs?follow=false")
    finally:
        ctx.active_log_streams.clear()

    assert response.status_code == 429


async def test_streams_that_take_the_last_slots_first_give_an_error_event(
    app: FastAPI,
    fake: FakeDocker,
    user_client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from wt.api import logs
    from wt.api.logs import MAX_LOG_STREAMS

    ctx: AppContext = app.state.ctx
    others = [object() for _ in range(MAX_LOG_STREAMS)]
    real_sse_response = logs.sse_response

    def fill_then_respond(body: AsyncGenerator[bytes]) -> StreamingResponse:
        # Other requests take all slots after the first check of this request.
        ctx.active_log_streams.update(others)
        return real_sse_response(body)

    monkeypatch.setattr(logs, "sse_response", fill_then_respond)
    try:
        response = await user_client.get("/api/containers/web/logs?follow=false")
        assert len(ctx.active_log_streams) == MAX_LOG_STREAMS
    finally:
        ctx.active_log_streams.clear()

    assert response.text == 'event: error\ndata: "Too many log streams"\n\n'


async def test_clients_lost_before_the_stream_starts_free_their_slots(
    app: FastAPI, fake: FakeDocker, user_client: httpx.AsyncClient
) -> None:
    from wt.api.logs import MAX_LOG_STREAMS

    ctx: AppContext = app.state.ctx
    browser = sessions.new_browser_token()
    tab, _ = sessions.create_session(ctx.engine, browser)
    for _ in range(MAX_LOG_STREAMS):
        await lose_client(
            app,
            "/api/containers/web/logs",
            f"{sessions.BROWSER_COOKIE}={browser}",
            f"Bearer {tab}",
        )

    response = await user_client.get("/api/containers/web/logs?follow=false")

    assert response.status_code == 200
    assert not ctx.active_log_streams


async def test_download_logs_handles_empty_and_multi_chunk_output(
    fake: FakeDocker, user_client: httpx.AsyncClient
) -> None:
    fake.log_lines["web"] = []
    empty = await user_client.get("/api/containers/web/logs.txt")
    assert empty.status_code == 200
    assert empty.text == ""

    fake.log_lines["web"] = [LogLine(None, "stdout", "x" * 200) for _ in range(100)]
    large = await user_client.get("/api/containers/web/logs.txt")
    assert large.status_code == 200
    assert large.text.count("\n") == 100


async def test_a_container_that_docker_no_longer_has_gives_an_error_event(
    fake: FakeDocker, user_client: httpx.AsyncClient
) -> None:
    # The inventory has web, but Docker removed it before the destroy event came.
    fake.remove("id-web")

    response = await user_client.get("/api/containers/web/logs?follow=false")

    assert response.status_code == 200
    assert response.text.startswith("event: error\ndata: ")
    assert fake.closed is True


async def test_download_gives_an_error_before_the_file_starts(
    fake: FakeDocker, user_client: httpx.AsyncClient
) -> None:
    fake.remove("id-web")
    gone = await user_client.get("/api/containers/web/logs.txt")
    fake.fail = True
    down = await user_client.get("/api/containers/web/logs.txt")

    assert gone.status_code == 404
    assert gone.json()["detail"] == "No container 'web'"
    assert down.status_code == 503
    assert "Docker is not there" in down.json()["detail"]
    assert fake.closed is True


OLDER = "/api/containers/web/logs/older"
BEFORE = datetime(2026, 1, 5, tzinfo=UTC)


def older_line(before: timedelta, text: str) -> LogLine:
    return LogLine(BEFORE - before, "stdout", text)


async def test_older_logs_gives_the_last_lines_before_a_time(
    fake: FakeDocker, user_client: httpx.AsyncClient
) -> None:
    second = timedelta(seconds=1)
    fake.log_lines["web"] = [
        *(older_line((502 - n) * second, f"line {n}") for n in range(502)),
        older_line(timedelta(), "the line at that time"),
    ]

    response = await user_client.get(OLDER, params={"before": BEFORE.isoformat()})

    assert response.status_code == 200
    body = response.json()
    assert [item["text"] for item in body["records"]] == [
        f"line {n}" for n in range(2, 502)
    ]
    assert body["more"] is True
    assert fake.closed is True


@pytest.mark.parametrize(
    "age", [timedelta(minutes=1), timedelta(hours=5), timedelta(days=90)]
)
async def test_older_logs_looks_back_until_the_start_of_the_log(
    fake: FakeDocker, user_client: httpx.AsyncClient, age: timedelta
) -> None:
    fake.log_lines["web"] = [
        older_line(age, "ERROR: db down"),
        older_line(age, "  at run"),
    ]

    response = await user_client.get(OLDER, params={"before": BEFORE.isoformat()})

    body = response.json()
    assert [item["message"] for item in body["records"]] == ["db down", "  at run"]
    assert [item["continues"] for item in body["records"]] == [False, True]
    assert body["more"] is False


async def test_older_logs_before_the_first_line_or_docker_is_empty(
    fake: FakeDocker, user_client: httpx.AsyncClient
) -> None:
    for before in ("2026-01-01T00:00:00Z", "0001-01-01T00:00:00Z"):
        response = await user_client.get(OLDER, params={"before": before})

        assert response.status_code == 200
        assert response.json() == {"records": [], "more": False}


async def test_older_logs_needs_a_time_with_a_time_zone(
    fake: FakeDocker, user_client: httpx.AsyncClient
) -> None:
    for params in ({}, {"before": "x"}, {"before": "2026-01-01T00:00:00"}):
        assert (await user_client.get(OLDER, params=params)).status_code == 422


async def test_older_logs_errors(
    fake: FakeDocker, user_client: httpx.AsyncClient
) -> None:
    params = {"before": BEFORE.isoformat()}
    unknown = await user_client.get("/api/containers/nope/logs/older", params=params)
    fake.remove("id-web")
    gone = await user_client.get(OLDER, params=params)
    fake.fail = True
    down = await user_client.get(OLDER, params=params)

    assert (unknown.status_code, gone.status_code) == (404, 404)
    assert down.status_code == 503
    assert "Docker is not there" in down.json()["detail"]
