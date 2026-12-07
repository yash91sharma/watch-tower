"""The metrics worker loop: poll, wait the interval of the settings, poll again.

The loop keeps one Docker client. When a poll cannot reach Docker, it closes the client
and makes a new one for the next poll. A settings change sets the new interval.
"""

import asyncio
from collections.abc import Awaitable, Callable

from sqlalchemy import Engine

from wt import clock
from wt.bus import Bus
from wt.config import Settings, load_settings, watch_settings
from wt.docker.types import DockerApi

# One poll. False: Docker was not available (see Sampler.poll).
Poll = Callable[[DockerApi], Awaitable[bool]]


async def run_metrics(
    poll: Poll, make_client: Callable[[], DockerApi], engine: Engine, bus: Bus
) -> None:
    """Run until WT stops it (task cancel)."""
    interval = (await asyncio.to_thread(load_settings, engine)).metrics_interval_seconds

    async def apply(settings: Settings) -> None:
        nonlocal interval
        interval = settings.metrics_interval_seconds

    async def poll_loop() -> None:
        client = make_client()
        try:
            while True:
                if not await poll(client):
                    await client.close()
                    client = make_client()
                await clock.sleep(interval)
        finally:
            await client.close()

    # A TaskGroup: when one task fails, it stops the other task too.
    async with asyncio.TaskGroup() as group:
        group.create_task(watch_settings(engine, bus, apply))
        group.create_task(poll_loop())
