"""Tests for the gzip compression of the API answers."""

import httpx
import pytest
from fastapi import FastAPI

from tests.integration.api.asgi_stream import open_stream
from wt.auth import sessions
from wt.context import AppContext

pytestmark = pytest.mark.anyio

HISTORY = "/api/metrics/vm/history?range=24h"


async def test_a_large_answer_is_compressed(user_client: httpx.AsyncClient) -> None:
    plain = await user_client.get(HISTORY, headers={"Accept-Encoding": "identity"})
    small = await user_client.get(HISTORY, headers={"Accept-Encoding": "gzip"})

    assert "content-encoding" not in plain.headers
    assert small.headers["content-encoding"] == "gzip"
    assert small.headers["vary"] == "Accept-Encoding"
    assert int(small.headers["content-length"]) < len(plain.content) / 2
    assert small.json() == plain.json()
    assert small.headers["cache-control"] == "no-store, private"


async def test_a_small_answer_is_not_compressed(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/health", headers={"Accept-Encoding": "gzip"})

    assert "content-encoding" not in response.headers


async def test_a_live_stream_is_not_compressed(app: FastAPI) -> None:
    """A compressed stream can keep an event back."""
    ctx: AppContext = app.state.ctx
    browser = sessions.new_browser_token()
    tab, _ = sessions.create_session(ctx.engine, browser)
    cookie = f"{sessions.BROWSER_COOKIE}={browser}"

    async with open_stream(
        app, "/api/stream", cookie, f"Bearer {tab}", accept_encoding="gzip"
    ) as stream:
        assert "content-encoding" not in stream.headers
        assert "event: docker" in await stream.next_chunk()
