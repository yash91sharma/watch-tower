"""Tests for SecurityHeadersMiddleware and is_api_path on raw ASGI messages."""

import pytest
from starlette.types import Message, Receive, Scope, Send

from wt.api.deps import is_api_path
from wt.api.headers import SecurityHeadersMiddleware

pytestmark = pytest.mark.anyio


async def _receive() -> Message:
    return {"type": "http.request"}


async def test_a_scope_that_is_not_http_goes_to_the_app_unchanged() -> None:
    seen: list[tuple[Scope, Receive, Send]] = []

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        seen.append((scope, receive, send))

    async def send(message: Message) -> None:
        pass

    scope: Scope = {"type": "lifespan"}
    await SecurityHeadersMiddleware(app)(scope, _receive, send)

    assert seen == [(scope, _receive, send)]


async def test_a_response_with_no_headers_key_gets_the_security_headers() -> None:
    sent: list[Message] = []

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        await send({"type": "http.response.start", "status": 200})

    async def send(message: Message) -> None:
        sent.append(message)

    scope: Scope = {"type": "http", "method": "GET", "path": "/api/x", "headers": []}
    await SecurityHeadersMiddleware(app)(scope, _receive, send)

    names = [name for name, _ in sent[0]["headers"]]
    assert b"content-security-policy" in names
    assert (b"cache-control", b"no-store, private") in sent[0]["headers"]


def test_is_api_path() -> None:
    assert is_api_path("/api")
    assert is_api_path("/api/health")
    assert not is_api_path("/apix")
    assert not is_api_path("/API")
    assert not is_api_path("/")
