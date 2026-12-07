"""Tests for GET /api/stream (SSE)."""

import asyncio
import json

import httpx
import pytest
from fastapi import FastAPI

from tests.integration.api.asgi_stream import lose_client, open_stream
from tests.wait import wait_until
from wt.api.stream import EVENT_MODELS, TOPICS
from wt.auth import sessions
from wt.bus import Topic
from wt.clock import FakeClock
from wt.context import AppContext

pytestmark = pytest.mark.anyio


def session_auth(ctx: AppContext) -> tuple[str, str]:
    browser = sessions.new_browser_token()
    tab, _ = sessions.create_session(ctx.engine, browser)
    return f"{sessions.BROWSER_COOKIE}={browser}", f"Bearer {tab}"


def parse(chunk: str) -> tuple[str, object]:
    lines = dict(line.split(": ", 1) for line in chunk.strip().splitlines())
    return lines["event"], json.loads(lines["data"])


async def test_first_event_is_the_docker_state(app: FastAPI) -> None:
    ctx: AppContext = app.state.ctx
    ctx.docker_state.connected = True

    async with open_stream(app, "/api/stream", *session_auth(ctx)) as stream:
        assert stream.status == 200
        assert stream.headers["content-type"].startswith("text/event-stream")
        assert stream.headers["cache-control"] == "no-store, no-cache, private"
        assert stream.headers["x-accel-buffering"] == "no"
        assert parse(await stream.next_chunk()) == ("docker", {"connected": True})


async def test_bus_events_arrive(app: FastAPI) -> None:
    ctx: AppContext = app.state.ctx
    async with open_stream(app, "/api/stream", *session_auth(ctx)) as stream:
        await stream.next_chunk()

        ctx.bus.publish(Topic.CONTAINER, {"name": "web"})
        ctx.bus.publish(Topic.SETTINGS)
        ctx.bus.publish(Topic.CHECK, {"running": True})
        ctx.bus.publish(Topic.METRICS, {"kind": "current"})
        ctx.bus.publish(Topic.NOTIFICATION)

        assert parse(await stream.next_chunk()) == ("container", {"name": "web"})
        assert parse(await stream.next_chunk()) == ("check", {"running": True})
        assert parse(await stream.next_chunk()) == ("metrics", {"kind": "current"})
        assert parse(await stream.next_chunk()) == ("notification", {})


def test_each_stream_topic_has_an_event_model() -> None:
    assert set(EVENT_MODELS) == set(TOPICS)


async def test_keep_alive_comment(app: FastAPI, clock: FakeClock) -> None:
    ctx: AppContext = app.state.ctx
    async with open_stream(app, "/api/stream", *session_auth(ctx)) as stream:
        await stream.next_chunk()

        assert await stream.next_chunk() == ": keep-alive\n\n"


async def test_disconnect_removes_the_subscriber(app: FastAPI) -> None:
    ctx: AppContext = app.state.ctx
    async with open_stream(app, "/api/stream", *session_auth(ctx)) as stream:
        await stream.next_chunk()
        assert ctx.bus.subscriber_count == 1  # No workers run in this test app.

    assert await wait_for_count(ctx, 0)


async def wait_for_count(ctx: AppContext, count: int) -> bool:
    await wait_until(lambda: ctx.bus.subscriber_count == count)
    return True


async def test_no_session_gives_401(app: FastAPI) -> None:
    async with open_stream(app, "/api/stream") as stream:
        assert stream.status == 401


async def test_logout_closes_only_the_revoked_stream(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    ctx: AppContext = app.state.ctx
    browser = sessions.new_browser_token()
    tab, _ = sessions.create_session(ctx.engine, browser)
    other, _ = sessions.create_session(ctx.engine, browser)
    cookie = f"{sessions.BROWSER_COOKIE}={browser}"
    async with open_stream(app, "/api/stream", cookie, f"Bearer {tab}") as stream:
        await stream.next_chunk()

        client.cookies.set(sessions.BROWSER_COOKIE, browser)
        assert (
            await client.post(
                "/api/auth/logout", headers={"Authorization": f"Bearer {other}"}
            )
        ).status_code == 204
        ctx.bus.publish(Topic.CONTAINER, {"name": "web"})
        assert parse(await stream.next_chunk()) == ("container", {"name": "web"})

        assert (
            await client.post(
                "/api/auth/logout", headers={"Authorization": f"Bearer {tab}"}
            )
        ).status_code == 204
        await asyncio.wait_for(stream.closed.wait(), timeout=2)

    assert await wait_for_count(ctx, 0)


async def test_deleted_session_closes_stream_on_keep_alive(
    app: FastAPI, clock: FakeClock
) -> None:
    ctx: AppContext = app.state.ctx
    browser = sessions.new_browser_token()
    tab, _ = sessions.create_session(ctx.engine, browser)
    cookie = f"{sessions.BROWSER_COOKIE}={browser}"
    async with open_stream(app, "/api/stream", cookie, f"Bearer {tab}") as stream:
        await stream.next_chunk()
        sessions.delete_session(ctx.engine, browser, tab)

        await asyncio.wait_for(stream.closed.wait(), timeout=2)

    assert await wait_for_count(ctx, 0)


async def test_session_check_runs_even_when_messages_arrive(
    app: FastAPI, clock: FakeClock
) -> None:
    """Frequent bus messages must not cancel or starve the periodic session check."""
    gate = asyncio.Event()
    tick_started = asyncio.Event()
    cancelled = 0
    original_sleep = clock.sleep

    async def gated_sleep(seconds: float) -> None:
        nonlocal cancelled
        tick_started.set()
        try:
            await gate.wait()
        except asyncio.CancelledError:
            cancelled += 1
            raise
        await original_sleep(seconds)

    clock.sleep = gated_sleep  # type: ignore[method-assign]
    ctx: AppContext = app.state.ctx
    browser = sessions.new_browser_token()
    tab, _ = sessions.create_session(ctx.engine, browser)
    cookie = f"{sessions.BROWSER_COOKIE}={browser}"
    async with open_stream(app, "/api/stream", cookie, f"Bearer {tab}") as stream:
        await stream.next_chunk()
        await asyncio.wait_for(tick_started.wait(), timeout=2)

        # A message arrives while the timer is pending, then the timer fires (still valid).
        ctx.bus.publish(Topic.METRICS, {"kind": "current"})
        assert parse(await stream.next_chunk()) == ("metrics", {"kind": "current"})
        assert cancelled == 0
        tick_started.clear()
        gate.set()
        gate = asyncio.Event()
        await asyncio.wait_for(tick_started.wait(), timeout=2)

        # Delete the session, publish another message, then release the next timer.
        sessions.delete_session(ctx.engine, browser, tab)
        ctx.bus.publish(Topic.METRICS, {"kind": "current"})
        assert parse(await stream.next_chunk()) == ("metrics", {"kind": "current"})
        assert cancelled == 0
        gate.set()

        await asyncio.wait_for(stream.closed.wait(), timeout=2)

    assert await wait_for_count(ctx, 0)


async def test_a_client_lost_before_the_stream_starts_leaves_no_subscriber(
    app: FastAPI,
) -> None:
    ctx: AppContext = app.state.ctx
    for _ in range(3):
        await lose_client(app, "/api/stream", *session_auth(ctx))

    assert await wait_for_count(ctx, 0)
