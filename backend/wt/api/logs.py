"""Container logs API: the live log (SSE) and the log download."""

import asyncio
import json
from collections.abc import AsyncGenerator
from contextlib import aclosing
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import TypeAdapter
from sqlmodel import Session

from wt import clock
from wt.api.deps import BrowserCookie, Ctx, get_live
from wt.api.sse import (
    SESSION_CHECK_SECONDS,
    cancel_tasks,
    is_revoked,
    session_hashes,
    session_is_valid,
    sse_doc,
    sse_response,
)
from wt.bus import Topic
from wt.context import AppContext
from wt.docker.inventory import LiveContainer
from wt.docker.logs import LogLine, Stream
from wt.docker.types import ContainerNotFoundError, DockerUnavailableError
from wt.logs.levels import Level, line_level

# The same tag as the other container routes.
router = APIRouter(prefix="/containers", tags=["containers"])

MAX_TAIL = 10_000
MAX_LOG_STREAMS = 10
TOO_MANY_STREAMS = "Too many log streams"
_DOWNLOAD_CHUNK_BYTES = 16_384


@dataclass(frozen=True)
class LogEntry:
    """A log line for the browser. level: WT finds it in the text (None: no level)."""

    time: datetime | None
    stream: Stream
    text: str
    level: Level | None


def log_entry(line: LogLine) -> LogEntry:
    return LogEntry(line.time, line.stream, line.text, line_level(line.text))


# Log entry -> JSON.
_LOG_ENTRY = TypeAdapter(LogEntry)


async def _log_lines(
    ctx: AppContext,
    live: LiveContainer,
    tail: int | None,
    since: datetime | None,
    follow: bool,
    until: datetime | None = None,
) -> AsyncGenerator[LogLine]:
    """The log lines of a container. Use it with aclosing: when the client goes, WT closes
    the Docker stream, then the Docker client.

    Docker ends the follow stream of a container that does not run at once. Then WT
    waits until the container changes (for example it starts), so that the client does
    not connect again each few seconds to get the same lines.
    """
    docker = ctx.docker_factory()
    try:
        # Subscribe before the Docker call, so that no change is lost.
        with ctx.bus.subscribe([Topic.CONTAINER]) as changes:
            async with aclosing(
                docker.logs(live.docker_id, tail, since, follow, until)
            ) as lines:
                async for line in lines:
                    yield line
            if follow and live.state != "running":
                while (await changes.get()).data.get("name") != live.name:
                    pass
    finally:
        await docker.close()


@router.get(
    "/{name}/logs",
    response_class=StreamingResponse,
    response_model=LogEntry,
    responses=sse_doc(LogEntry),
)
async def container_logs(
    name: str,
    request: Request,
    ctx: Ctx,
    tail: Annotated[int, Query(ge=0, le=MAX_TAIL)] = 500,
    follow: bool = True,
    since: datetime | None = None,
    until: datetime | None = None,
    wt_browser: BrowserCookie = None,
) -> StreamingResponse:
    """The log as SSE: one event per line, {time, stream, text, level}. With `until`,
    use follow=false: the lines from `since` to `until`.

    When the client goes or the session ends, WT stops the Docker log stream.
    """
    live = await asyncio.to_thread(_live, ctx, name)
    if len(ctx.active_log_streams) >= MAX_LOG_STREAMS:
        raise HTTPException(429, TOO_MANY_STREAMS)
    browser_hash, token_hash = session_hashes(request, wt_browser)

    async def events() -> AsyncGenerator[bytes]:
        # The generator takes the slot. If the client goes before the generator starts,
        # there is no slot to free.
        if len(ctx.active_log_streams) >= MAX_LOG_STREAMS:
            # Other streams took the last slots after the check above.
            yield f"event: error\ndata: {json.dumps(TOO_MANY_STREAMS)}\n\n".encode()
            return
        slot = object()
        ctx.active_log_streams.add(slot)
        try:
            with ctx.bus.subscribe([Topic.AUTH]) as auth_sub:
                async with aclosing(
                    _log_lines(ctx, live, tail, since, follow, until)
                ) as lines:
                    next_line: asyncio.Task[LogLine] = asyncio.create_task(
                        _next_line(lines)
                    )
                    next_auth = asyncio.create_task(auth_sub.get())
                    tick = asyncio.create_task(clock.sleep(SESSION_CHECK_SECONDS))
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
                                except (
                                    DockerUnavailableError,
                                    ContainerNotFoundError,
                                ) as error:
                                    yield (
                                        f"event: error\ndata: {json.dumps(str(error))}\n\n"
                                    ).encode()
                                    return
                                yield (
                                    b"data: "
                                    + _LOG_ENTRY.dump_json(log_entry(line))
                                    + b"\n\n"
                                )
                                next_line = asyncio.create_task(_next_line(lines))
                            if next_auth in done:
                                message = next_auth.result()
                                next_auth = asyncio.create_task(auth_sub.get())
                                if is_revoked(message, token_hash):
                                    return
                            if tick in done:
                                if not await session_is_valid(
                                    ctx.engine, browser_hash, token_hash
                                ):
                                    return
                                tick = asyncio.create_task(
                                    clock.sleep(SESSION_CHECK_SECONDS)
                                )
                    finally:
                        await cancel_tasks(next_line, next_auth, tick)
        finally:
            ctx.active_log_streams.discard(slot)

    return sse_response(events())


@router.get("/{name}/logs.txt", response_class=StreamingResponse)
async def download_logs(name: str, ctx: Ctx) -> StreamingResponse:
    """The full log as a text file, no follow. Line: <time> <stream> <text>.

    WT checks the container in Docker first: after the 200 header, an error can only
    break the file.
    """
    live = await asyncio.to_thread(_live, ctx, name)
    docker = ctx.docker_factory()
    try:
        await docker.inspect(live.docker_id)
    except ContainerNotFoundError:
        raise HTTPException(404, f"No container {name!r}") from None
    except DockerUnavailableError as error:
        raise HTTPException(503, str(error)) from None
    finally:
        await docker.close()

    async def text() -> AsyncGenerator[str]:
        buf: list[str] = []
        size = 0
        async with aclosing(_log_lines(ctx, live, None, None, False)) as lines:
            async for line in lines:
                time = (
                    line.time.isoformat().replace("+00:00", "Z") if line.time else "-"
                )
                entry = f"{time} {line.stream} {line.text}\n"
                buf.append(entry)
                size += len(entry)
                if size >= _DOWNLOAD_CHUNK_BYTES:
                    yield "".join(buf)
                    buf.clear()
                    size = 0
        if buf:
            yield "".join(buf)

    filename = f"{name}-{clock.now().date().isoformat()}.log"
    return StreamingResponse(
        text(),
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _live(ctx: AppContext, name: str) -> LiveContainer:
    with Session(ctx.engine) as session:
        return get_live(session, ctx.inventory, name)[1]


async def _next_line(lines: AsyncGenerator[LogLine]) -> LogLine:
    return await anext(lines)
