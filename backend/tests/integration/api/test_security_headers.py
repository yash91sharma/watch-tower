"""Tests for the security headers on all responses."""

import httpx
import pytest
from fastapi import FastAPI

from tests.integration.api.asgi_stream import open_stream
from wt.auth import sessions
from wt.context import AppContext

EXPECTED = {
    "content-security-policy": (
        "default-src 'self'; img-src 'self' data:; "
        "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; "
        "base-uri 'none'; form-action 'self'; object-src 'none'"
    ),
    "x-content-type-options": "nosniff",
    "referrer-policy": "same-origin",
    "strict-transport-security": "max-age=31536000",
}


@pytest.mark.anyio
@pytest.mark.parametrize("path", ["/api/health", "/api/no-such-route"])
async def test_security_headers_on_api_responses(
    client: httpx.AsyncClient, path: str
) -> None:
    response = await client.get(path)

    for name, value in EXPECTED.items():
        assert response.headers[name] == value
    assert response.headers["cache-control"] == "no-store, private"


@pytest.mark.anyio
async def test_sse_keeps_its_own_cache_control(app: FastAPI) -> None:
    ctx: AppContext = app.state.ctx
    cookie = f"{sessions.COOKIE}={sessions.create_session(ctx.engine)}"

    async with open_stream(app, "/api/stream", cookie) as stream:
        assert stream.headers["cache-control"] == "no-cache"
        assert stream.headers["strict-transport-security"] == "max-age=31536000"
