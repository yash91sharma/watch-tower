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

# None: the stream ends. An error: the stream fails.
type _EventQueue = asyncio.Queue[DockerEvent | DockerUnavailableError | None]

# Docker saves a longer line in parts of this size. `tail` counts the parts.
_PART_CHARS = 16_384


def _last_lines(lines: list[LogLine], tail: int) -> list[LogLine]:
    """The last lines that fit in `tail` parts."""
    for index in range(len(lines) - 1, -1, -1):
        tail -= len(lines[index].text) // _PART_CHARS + 1
        if tail < 0:
            return lines[index + 1 :]
    return lines


class FakeDocker:
    def __init__(self) -> None:
        self.containers: dict[str, ContainerInfo] = {}
        # True: each call fails as if Docker is not there.
        self.fail = False
        # Set: each ping waits for this event, as if Docker accepts but does not answer.
        self.hang: asyncio.Event | None = None
        # The ids of the containers that Docker cannot read (an error for each inspect).
        self.broken: set[str] = set()
        self.closed = False
        # The queue of the open event stream. None: no stream is open.
        self._events: _EventQueue | None = None
        # Container name -> its log lines.
        self.log_lines: dict[str, list[LogLine]] = {}
        # Container name -> its log stream fails after this many lines.
        self.log_fail_after: dict[str, int] = {}
        # Container name -> its logs call waits for this event, as if Docker does not answer.
        self.log_hang: dict[str, asyncio.Event] = {}
        # The container name and the `tail` of each logs call.
        self.log_calls: list[tuple[str, int | None]] = []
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

    def cut_stream(self) -> None:
        """As the socket proxy after 10 minutes with no event: the stream has no end."""
        if self._events is not None:
            self._events.put_nowait(DockerUnavailableError("The stream is cut (fake)"))

    # DockerApi.

    def _check(self) -> None:
        if self.fail:
            raise DockerUnavailableError("Docker is not there (fake)")

    async def ping(self) -> None:
        self._check()
        if self.hang is not None:
            await self.hang.wait()

    async def container_ids(self) -> list[str]:
        self._check()
        return list(self.containers)

    async def inspect(self, container_id: str) -> ContainerInfo:
        self._check()
        if container_id in self.broken:
            raise DockerUnavailableError("Docker error 500: bad layer (fake)")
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
        queue: _EventQueue = asyncio.Queue()
        self._events = queue
        return self._read_events(queue)

    async def _read_events(self, queue: _EventQueue) -> AsyncIterator[DockerEvent]:
        while (event := await queue.get()) is not None:
            if isinstance(event, DockerUnavailableError):
                raise event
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
        self.log_calls.append((info.name, tail))
        if (hang := self.log_hang.get(info.name)) is not None:
            await hang.wait()
        lines = self.log_lines.get(info.name, [])
        if since is not None:
            lines = [line for line in lines if line.time is None or line.time >= since]
        if until is not None:
            lines = [line for line in lines if line.time is None or line.time <= until]
        if tail is not None:
            lines = _last_lines(lines, tail)
        fail_after = self.log_fail_after.get(info.name)
        for index, line in enumerate(lines):
            if index == fail_after:
                raise DockerUnavailableError("The log stream is cut (fake)")
            yield line
        if follow and info.state == "running":
            # As Docker: the follow stream of a container that does not run ends at
            # once. Else no new lines come: wait until the reader stops.
            await asyncio.Event().wait()

    async def close(self) -> None:
        self.closed = True
