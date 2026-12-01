"""Container logs API: the live log (SSE) and the log download."""

import asyncio
import json
from collections.abc import AsyncGenerator
from contextlib import aclosing
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import TypeAdapter
from sqlmodel import Session

from wt import clock
from wt.api.deps import Ctx, SessionCookie, get_live
from wt.api.stream import is_revoked, sse_response
from wt.auth import sessions
from wt.bus import Topic
from wt.context import AppContext
from wt.docker.client import DockerUnavailableError
from wt.docker.inventory import LiveContainer
from wt.docker.logs import LogLine

# The same tag as the other container routes.
router = APIRouter(prefix="/containers", tags=["containers"])

MAX_TAIL = 10_000
MAX_LOG_STREAMS = 10
SESSION_CHECK_SECONDS = 15


# Docker log line -> JSON.
_LOG_LINE = TypeAdapter(LogLine)


async def _log_lines(
    ctx: AppContext,
    live: LiveContainer,
    tail: int | None,
    since: datetime | None,
    follow: bool,
) -> AsyncGenerator[LogLine]:
    """The log lines of a container. Use it with aclosing: when the client goes, WT closes
    the Docker stream, then the Docker client.
    """
    docker = ctx.docker_factory()
    try:
        async with aclosing(docker.logs(live.docker_id, tail, since, follow)) as lines:
            async for line in lines:
                yield line
    finally:
        await docker.close()


@router.get("/{name}/logs", response_class=StreamingResponse)
async def container_logs(
    name: str,
    ctx: Ctx,
    tail: Annotated[int, Query(ge=0, le=MAX_TAIL)] = 500,
    follow: bool = True,
    since: datetime | None = None,
    wt_session: SessionCookie = None,
) -> StreamingResponse:
    """The log as SSE: one event per line, {time, stream, text}.

    When the client goes or the session ends, WT stops the Docker log stream.
    """
    live = await asyncio.to_thread(_live, ctx, name)
    if len(ctx.active_log_streams) >= MAX_LOG_STREAMS:
        raise HTTPException(429, "Too many log streams")
    slot = object()
    ctx.active_log_streams.add(slot)
    token_hash = sessions.hash_token(wt_session or "")

    async def events() -> AsyncGenerator[str]:
        try:
            with ctx.bus.subscribe([Topic.AUTH]) as auth_sub:
                async with aclosing(
                    _log_lines(ctx, live, tail, since, follow)
                ) as lines:
                    next_line = asyncio.ensure_future(anext(lines))
                    next_auth = asyncio.ensure_future(auth_sub.get())
                    tick = asyncio.ensure_future(clock.sleep(SESSION_CHECK_SECONDS))
                    try:
                        while True:
                            done, _ = await asyncio.wait(
                                {next_line, next_auth, tick},
                                return_when=asyncio.FIRST_COMPLETED,
                            )
                            if next_line in done:
                                try:
                                    line = next_line.result()
                                except StopAsyncIteration:
                                    return
                                except DockerUnavailableError as error:
                                    yield f"event: error\ndata: {json.dumps(str(error))}\n\n"
                                    return
                                yield f"data: {_LOG_LINE.dump_json(line).decode()}\n\n"
                                next_line = asyncio.ensure_future(anext(lines))
                            if next_auth in done:
                                message = next_auth.result()
                                next_auth = asyncio.ensure_future(auth_sub.get())
                                if is_revoked(message, token_hash):
                                    return
                            if tick in done:
                                if not await asyncio.to_thread(
                                    sessions.is_session_valid, ctx.engine, token_hash
                                ):
                                    return
                                tick = asyncio.ensure_future(
                                    clock.sleep(SESSION_CHECK_SECONDS)
                                )
                    finally:
                        for task in (next_line, next_auth, tick):
                            task.cancel()
                        await asyncio.gather(
                            next_line, next_auth, tick, return_exceptions=True
                        )
        finally:
            ctx.active_log_streams.discard(slot)

    return sse_response(events())


@router.get("/{name}/logs.txt", response_class=StreamingResponse)
async def download_logs(name: str, ctx: Ctx) -> StreamingResponse:
    """The full log as a text file, no follow. Line: <time> <stream> <text>."""
    live = await asyncio.to_thread(_live, ctx, name)

    async def text() -> AsyncGenerator[str]:
        async with aclosing(_log_lines(ctx, live, None, None, False)) as lines:
            async for line in lines:
                time = (
                    line.time.isoformat().replace("+00:00", "Z") if line.time else "-"
                )
                yield f"{time} {line.stream} {line.text}\n"

    filename = f"{name}-{clock.now().date().isoformat()}.log"
    return StreamingResponse(
        text(),
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _live(ctx: AppContext, name: str) -> LiveContainer:
    with Session(ctx.engine) as session:
        return get_live(session, ctx.inventory, name)[1]
