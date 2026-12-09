"""Shared SSE helpers: response headers, session checks, and task cleanup."""

import asyncio
from collections.abc import AsyncGenerator
from typing import Any

from fastapi import Request
from fastapi.responses import StreamingResponse
from sqlalchemy import Engine

from wt.api.deps import bearer_token
from wt.auth import sessions
from wt.bus import Message

SESSION_CHECK_SECONDS = 15


def session_hashes(request: Request, wt_browser: str | None) -> tuple[str, str]:
    """Return `(browser_hash, token_hash)` for an already-authenticated SSE request."""
    tab_token = bearer_token(request.headers.get("authorization"))
    return (
        sessions.hash_token(wt_browser or ""),
        sessions.hash_token(tab_token or ""),
    )


def is_revoked(message: Message, token_hash: str) -> bool:
    """True if an auth revocation event applies to `token_hash` (or all sessions)."""
    revoked = message.data.get("token_hash")
    return revoked is None or revoked == token_hash


def sse_doc(*models: type) -> dict[int | str, dict[str, Any]]:
    """The OpenAPI 200 response of an SSE route: the data of each event is one of `models`.

    The route also sets `response_model` to the models, so that the doc has their
    schemas. FastAPI does not use the response model, because the route returns a
    StreamingResponse.
    """
    refs = [{"$ref": f"#/components/schemas/{model.__name__}"} for model in models]
    schema = refs[0] if len(refs) == 1 else {"anyOf": refs}
    return {
        200: {
            "description": "SSE. The data of each event is JSON.",
            "content": {"text/event-stream": {"schema": schema}},
        }
    }


def sse_response(
    events: AsyncGenerator[str] | AsyncGenerator[bytes],
) -> StreamingResponse:
    """An SSE response. No cache, and no buffer in a reverse proxy."""
    return StreamingResponse(
        events,
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store, no-cache, private",
            "X-Accel-Buffering": "no",
        },
    )


async def session_is_valid(engine: Engine, browser_hash: str, token_hash: str) -> bool:
    """Check in a worker thread that the session still exists and has not expired."""
    return await asyncio.to_thread(
        sessions.is_session_valid, engine, browser_hash, token_hash
    )


async def cancel_tasks(*tasks: asyncio.Task[object]) -> None:
    """Cancel all pending tasks and wait for them to stop."""
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
