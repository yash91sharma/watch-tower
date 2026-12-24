"""FakeDocker: the DockerApi interface in memory, for tests with no Docker."""

import asyncio
from collections.abc import AsyncGenerator, AsyncIterator
from datetime import datetime

from wt.docker.logs import LogLine
from wt.docker.types import (
    ContainerInfo,
    ContainerNotFoundError,
    ContainerStats,
    DockerEvent,
    DockerUnavailableError,
)


class FakeDocker:
    def __init__(self) -> None:
        self.containers: dict[str, ContainerInfo] = {}
        # True: each call fails as if Docker is not there.
        self.fail = False
        self.closed = False
        # The queue of the open event stream. None: no stream is open.
        self._events: asyncio.Queue[DockerEvent | None] | None = None
        # Container name -> its log lines.
        self.log_lines: dict[str, list[LogLine]] = {}
        # Container name -> its stats sample.
        self.stats_values: dict[str, ContainerStats] = {}

    # Test controls.

    def add(self, info: ContainerInfo) -> None:
        self.containers[info.id] = info

    def remove(self, container_id: str) -> None:
        self.containers.pop(container_id, None)

    def emit(self, event: DockerEvent) -> None:
        """As Docker: only an open stream gets the event."""
        if self._events is not None:
            self._events.put_nowait(event)

    def end_stream(self) -> None:
        if self._events is not None:
            self._events.put_nowait(None)

    # DockerApi.

    def _check(self) -> None:
        if self.fail:
            raise DockerUnavailableError("Docker is not there (fake)")

    async def ping(self) -> None:
        self._check()

    async def container_ids(self) -> list[str]:
        self._check()
        return list(self.containers)

    async def inspect(self, container_id: str) -> ContainerInfo:
        self._check()
        for info in self.containers.values():
            if container_id in (info.id, info.name):
                return info
        raise ContainerNotFoundError(container_id)

    async def stats(self, container_id: str) -> ContainerStats:
        info = await self.inspect(container_id)
        stats = self.stats_values.get(info.name)
        if stats is None:
            raise DockerUnavailableError(f"No fake stats for {info.name}")
        return stats

    def events(self) -> AsyncIterator[DockerEvent]:
        """As Docker: the stream opens at the call, before the first read."""
        self._check()
        queue: asyncio.Queue[DockerEvent | None] = asyncio.Queue()
        self._events = queue
        return self._read_events(queue)

    async def _read_events(
        self, queue: asyncio.Queue[DockerEvent | None]
    ) -> AsyncIterator[DockerEvent]:
        while (event := await queue.get()) is not None:
            yield event

    async def logs(
        self,
        container_id: str,
        tail: int | None,
        since: datetime | None,
        follow: bool,
        until: datetime | None = None,
        tty: bool | None = None,
    ) -> AsyncGenerator[LogLine]:
        info = await self.inspect(container_id)
        lines = self.log_lines.get(info.name, [])
        if since is not None:
            lines = [line for line in lines if line.time is None or line.time >= since]
        if until is not None:
            lines = [line for line in lines if line.time is None or line.time <= until]
        if tail is not None:
            lines = lines[-tail:] if tail else []
        for line in lines:
            yield line
        if follow and info.state == "running":
            # As Docker: the follow stream of a container that does not run ends at
            # once. Else no new lines come: wait until the reader stops.
            await asyncio.Event().wait()

    async def close(self) -> None:
        self.closed = True
