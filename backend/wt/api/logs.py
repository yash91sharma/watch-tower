"""Container logs API: the live log (SSE), older lines and the log download."""

import asyncio
import json
from collections.abc import AsyncGenerator
from contextlib import aclosing
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import AwareDatetime, BaseModel, TypeAdapter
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
from wt.docker.logs import LogLine
from wt.docker.types import ContainerNotFoundError, DockerUnavailableError
from wt.logs.record import LogRecord, RecordReader

# The same tag as the other container routes.
router = APIRouter(prefix="/containers", tags=["containers"])

MAX_TAIL = 10_000
MAX_LOG_STREAMS = 10
TOO_MANY_STREAMS = "Too many log streams"
_DOWNLOAD_CHUNK_BYTES = 16_384


OLDER_LINES = 500
# Docker reads the log from `since`. So WT looks at the time just before first: this is
# fast for a large log. None: the full log.
_OLDER_WINDOWS = (timedelta(hours=1), timedelta(days=1), None)
# No log is older than Docker. An earlier time can be too small for a calculation.
_FIRST_TIME = datetime(2000, 1, 1, tzinfo=UTC)

# Log record -> JSON.
_LOG_RECORD = TypeAdapter(LogRecord)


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
    response_model=LogRecord,
    responses=sse_doc(LogRecord),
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
    """The log as SSE: one event per line, a LogRecord. With `until`,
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
        reader = RecordReader()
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
                                    + _LOG_RECORD.dump_json(reader.read(line))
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


class OlderLogs(BaseModel):
    """The lines before a time, oldest first. more: there are lines before them too."""

    records: list[LogRecord]
    more: bool


@router.get("/{name}/logs/older")
async def older_logs(name: str, before: AwareDatetime, ctx: Ctx) -> OlderLogs:
    """The last 500 lines before a time, for the scroll to older lines."""
    live = await asyncio.to_thread(_live, ctx, name)
    # `until` includes its time. The page has the line of `before`.
    until = max(before, _FIRST_TIME) - timedelta(microseconds=1)
    lines: list[LogLine] = []
    try:
        for window in _OLDER_WINDOWS:
            since = until - window if window else None
            # One line more, to know if there are lines before.
            async with aclosing(
                _log_lines(ctx, live, OLDER_LINES + 1, since, False, until)
            ) as stream:
                lines = [line async for line in stream]
            if len(lines) > OLDER_LINES:
                break
    except ContainerNotFoundError:
        raise HTTPException(404, f"No container {name!r}") from None
    except DockerUnavailableError as error:
        raise HTTPException(503, str(error)) from None
    reader = RecordReader()
    return OlderLogs(
        records=[reader.read(line) for line in lines[-OLDER_LINES:]],
        more=len(lines) > OLDER_LINES,
    )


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
