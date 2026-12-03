"""Tests for GET /api/stream (SSE)."""

import asyncio
import json

import httpx
import pytest
from fastapi import FastAPI

from tests.integration.api.asgi_stream import open_stream
from wt.auth import sessions
from wt.bus import Topic
from wt.clock import FakeClock
from wt.context import AppContext

pytestmark = pytest.mark.anyio


def session_cookie(ctx: AppContext) -> str:
    return f"{sessions.COOKIE}={sessions.create_session(ctx.engine)}"


def parse(chunk: str) -> tuple[str, object]:
    lines = dict(line.split(": ", 1) for line in chunk.strip().splitlines())
    return lines["event"], json.loads(lines["data"])


async def test_first_event_is_the_docker_state(app: FastAPI) -> None:
    ctx: AppContext = app.state.ctx
    ctx.docker_state.connected = True

    async with open_stream(app, "/api/stream", session_cookie(ctx)) as stream:
        assert stream.status == 200
        assert stream.headers["content-type"].startswith("text/event-stream")
        assert stream.headers["cache-control"] == "no-store, no-cache, private"
        assert stream.headers["x-accel-buffering"] == "no"
        assert parse(await stream.next_chunk()) == ("docker", {"connected": True})


async def test_bus_events_arrive(app: FastAPI) -> None:
    ctx: AppContext = app.state.ctx
    async with open_stream(app, "/api/stream", session_cookie(ctx)) as stream:
        await stream.next_chunk()

        ctx.bus.publish(Topic.CONTAINER, {"name": "web"})
        ctx.bus.publish(Topic.SETTINGS)
        ctx.bus.publish(Topic.CHECK, {"running": True})
        ctx.bus.publish(Topic.METRICS, {"kind": "current"})

        assert parse(await stream.next_chunk()) == ("container", {"name": "web"})
        assert parse(await stream.next_chunk()) == ("check", {"running": True})
        assert parse(await stream.next_chunk()) == ("metrics", {"kind": "current"})


async def test_keep_alive_comment(app: FastAPI, clock: FakeClock) -> None:
    ctx: AppContext = app.state.ctx
    async with open_stream(app, "/api/stream", session_cookie(ctx)) as stream:
        await stream.next_chunk()

        assert await stream.next_chunk() == ": keep-alive\n\n"


async def test_disconnect_removes_the_subscriber(app: FastAPI) -> None:
    ctx: AppContext = app.state.ctx
    async with open_stream(app, "/api/stream", session_cookie(ctx)) as stream:
        await stream.next_chunk()
        assert ctx.bus.subscriber_count == 1  # No workers run in this test app.

    assert await wait_for_count(ctx, 0)


async def wait_for_count(ctx: AppContext, count: int) -> bool:
    async with asyncio.timeout(2):
        while ctx.bus.subscriber_count != count:
            await asyncio.sleep(0.01)  # noqa: TID251  (real wait for the cleanup)
    return True


async def test_no_session_gives_401(app: FastAPI) -> None:
    async with open_stream(app, "/api/stream") as stream:
        assert stream.status == 401


async def test_logout_closes_only_the_revoked_stream(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    ctx: AppContext = app.state.ctx
    token = sessions.create_session(ctx.engine)
    other = sessions.create_session(ctx.engine)
    async with open_stream(app, "/api/stream", f"{sessions.COOKIE}={token}") as stream:
        await stream.next_chunk()

        client.cookies.set(sessions.COOKIE, other)
        assert (await client.post("/api/auth/logout")).status_code == 204
        ctx.bus.publish(Topic.CONTAINER, {"name": "web"})
        assert parse(await stream.next_chunk()) == ("container", {"name": "web"})

        client.cookies.set(sessions.COOKIE, token)
        assert (await client.post("/api/auth/logout")).status_code == 204
        await asyncio.wait_for(stream.closed.wait(), timeout=2)

    assert await wait_for_count(ctx, 0)


async def test_deleted_session_closes_stream_on_keep_alive(
    app: FastAPI, clock: FakeClock
) -> None:
    ctx: AppContext = app.state.ctx
    token = sessions.create_session(ctx.engine)
    async with open_stream(app, "/api/stream", f"{sessions.COOKIE}={token}") as stream:
        await stream.next_chunk()
        sessions.delete_session(ctx.engine, token)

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
    token = sessions.create_session(ctx.engine)
    async with open_stream(app, "/api/stream", f"{sessions.COOKIE}={token}") as stream:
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
        sessions.delete_session(ctx.engine, token)
        ctx.bus.publish(Topic.METRICS, {"kind": "current"})
        assert parse(await stream.next_chunk()) == ("metrics", {"kind": "current"})
        assert cancelled == 0
        gate.set()

        await asyncio.wait_for(stream.closed.wait(), timeout=2)

    assert await wait_for_count(ctx, 0)
