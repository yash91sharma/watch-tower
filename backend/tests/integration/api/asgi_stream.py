"""Test helper: open a streaming GET on an ASGI app, read chunks, then disconnect.

httpx's ASGITransport waits for the full response, so it cannot read an endless stream.
"""

import asyncio
import contextlib
from collections.abc import AsyncGenerator, MutableMapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from fastapi import FastAPI
from starlette.requests import ClientDisconnect

REQUEST = {"type": "http.request", "body": b"", "more_body": False}


@dataclass
class Stream:
    status: int = 0
    headers: dict[str, str] = field(default_factory=dict[str, str])
    _chunks: asyncio.Queue[bytes] = field(default_factory=asyncio.Queue[bytes])
    closed: asyncio.Event = field(default_factory=asyncio.Event)

    async def next_chunk(self, timeout: float = 2) -> str:
        return (await asyncio.wait_for(self._chunks.get(), timeout)).decode()


def _scope(
    path: str, cookie: str, authorization: str, accept_encoding: str = ""
) -> dict[str, Any]:
    headers = [(b"host", b"wt")]
    if cookie:
        headers.append((b"cookie", cookie.encode()))
    if authorization:
        headers.append((b"authorization", authorization.encode()))
    if accept_encoding:
        headers.append((b"accept-encoding", accept_encoding.encode()))
    return {
        "type": "http",
        # As Uvicorn: with spec 2.3, Starlette stops a stream when receive() gives a disconnect.
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "https",
        "path": path.partition("?")[0],
        "raw_path": path.partition("?")[0].encode(),
        "query_string": path.partition("?")[2].encode(),
        "headers": headers,
        "client": ("127.0.0.1", 1234),
        "server": ("wt", 443),
    }


@asynccontextmanager
async def open_stream(
    app: FastAPI,
    path: str,
    cookie: str = "",
    authorization: str = "",
    accept_encoding: str = "",
) -> AsyncGenerator[Stream]:
    stream = Stream()
    started = asyncio.Event()
    disconnect = asyncio.Event()
    sent_request = False

    async def receive() -> dict[str, Any]:
        nonlocal sent_request
        if not sent_request:
            sent_request = True
            return REQUEST
        await disconnect.wait()
        return {"type": "http.disconnect"}

    async def send(message: MutableMapping[str, Any]) -> None:
        if message["type"] == "http.response.start":
            stream.status = message["status"]
            stream.headers = {
                key.decode(): value.decode() for key, value in message["headers"]
            }
            started.set()
        elif message["type"] == "http.response.body":
            if message.get("body"):
                stream._chunks.put_nowait(message["body"])  # pyright: ignore[reportPrivateUsage]
            if not message.get("more_body", False):
                stream.closed.set()

    scope = _scope(path, cookie, authorization, accept_encoding)
    task = asyncio.create_task(app(scope, receive, send))
    try:
        await asyncio.wait_for(started.wait(), 2)
        yield stream
    finally:
        disconnect.set()
        await asyncio.wait_for(task, 5)


async def lose_client(
    app: FastAPI, path: str, cookie: str = "", authorization: str = ""
) -> None:
    """Run a streaming GET for a client that is gone before the response starts.

    As an ASGI 2.4 server: send() raises OSError, and Starlette raises ClientDisconnect
    before the body generator starts. (Uvicorn on h11 uses spec 2.3 today.)
    """
    scope = _scope(path, cookie, authorization)
    scope["asgi"]["spec_version"] = "2.4"

    async def receive() -> dict[str, Any]:
        return REQUEST

    async def send(message: MutableMapping[str, Any]) -> None:
        raise OSError("The client is gone")

    with contextlib.suppress(ClientDisconnect):
        await asyncio.wait_for(app(scope, receive, send), 5)
