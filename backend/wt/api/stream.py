"""GET /api/stream: one SSE stream with live updates for the UI.

On connect it sends the current Docker connection state first. Then it sends the bus
messages for `container`, `check`, `docker` and `metrics`. Every 15 s it checks that
the session is still valid, and sends a keep-alive comment when no message arrived.
"""

import asyncio
import json
from collections.abc import AsyncGenerator

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from wt import clock
from wt.api.deps import BrowserCookie, Ctx
from wt.api.sse import (
    SESSION_CHECK_SECONDS,
    cancel_tasks,
    is_revoked,
    session_hashes,
    session_is_valid,
    sse_response,
)
from wt.bus import Message, Topic
from wt.context import AppContext

router = APIRouter(tags=["stream"])

TOPICS = (
    Topic.CONTAINER,
    Topic.CHECK,
    Topic.DOCKER,
    Topic.METRICS,
    Topic.NOTIFICATION,
)


def _sse(message: Message) -> str:
    return f"event: {message.topic.value}\ndata: {json.dumps(dict(message.data))}\n\n"


@router.get("/stream", response_class=StreamingResponse)
async def stream(
    request: Request, ctx: Ctx, wt_browser: BrowserCookie = None
) -> StreamingResponse:
    browser_hash, token_hash = session_hashes(request, wt_browser)
    return sse_response(_events(ctx, browser_hash, token_hash))


async def _events(
    ctx: AppContext, browser_hash: str, token_hash: str
) -> AsyncGenerator[str]:
    """Run until the client goes (Starlette cancels it) or the session ends.

    The generator subscribes itself. If the client goes before the generator starts,
    there is no subscription to clean up.
    """
    engine = ctx.engine
    with ctx.bus.subscribe((*TOPICS, Topic.AUTH)) as subscription:
        yield _sse(Message(Topic.DOCKER, {"connected": ctx.docker_state.connected}))
        next_message = asyncio.create_task(subscription.get())
        tick = asyncio.create_task(clock.sleep(SESSION_CHECK_SECONDS))
        idle = True
        try:
            while True:
                done, _ = await asyncio.wait(
                    {next_message, tick}, return_when=asyncio.FIRST_COMPLETED
                )
                if next_message in done:
                    message = next_message.result()
                    next_message = asyncio.create_task(subscription.get())
                    if message.topic is Topic.AUTH:
                        if is_revoked(message, token_hash):
                            return
                    else:
                        idle = False
                        yield _sse(message)
                if tick in done:
                    if not await session_is_valid(engine, browser_hash, token_hash):
                        return
                    if idle:
                        yield ": keep-alive\n\n"
                    idle = True
                    tick = asyncio.create_task(clock.sleep(SESSION_CHECK_SECONDS))
        finally:
            await cancel_tasks(next_message, tick)
