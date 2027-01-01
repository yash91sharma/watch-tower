# aiodocker has no types for its **kwargs. This is the only file that calls aiodocker.
# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false, reportUnknownParameterType=false
"""Docker API client (aiodocker).

WT reads Docker through a read-only socket proxy (DOCKER_HOST). Pure modules import
types and `DockerApi` from `wt.docker.types` without pulling in `aiodocker`.
"""

import json
import socket
from collections import deque
from collections.abc import AsyncGenerator, AsyncIterator, Generator, Mapping
from contextlib import contextmanager
from datetime import datetime
from typing import Any

import aiodocker  # noqa: TID251  (the only module that uses aiodocker)
import aiohttp
from aiohappyeyeballs import AddrInfoType

from wt.docker.logs import LogDecoder, LogLine
from wt.docker.types import (
    EVENT_ACTIONS,
    ContainerInfo,
    ContainerNotFoundError,
    ContainerStats,
    DockerEvent,
    DockerUnavailableError,
    container_info,
    container_stats,
    docker_event,
)
from wt.net import learn_docker_ips, run_in_dns_thread

# A call that gets no answer in this time (seconds) is an error. Without a limit, 1
# container that hangs stops the metrics and the alerts of all containers.
CALL_SECONDS = 30.0
STATS_SECONDS = 10.0


@contextmanager
def _errors() -> Generator[None]:
    """Change aiodocker and network errors to WT errors."""
    try:
        yield
    except aiodocker.DockerError as error:
        if error.status == 404:
            raise ContainerNotFoundError(error.message) from None
        raise DockerUnavailableError(
            f"Docker error {error.status}: {error.message}"
        ) from None
    except (aiohttp.ClientError, OSError, TimeoutError) as error:
        # A timeout has no text.
        reason = str(error) or "no answer in time"
        raise DockerUnavailableError(f"Cannot connect to Docker: {reason}") from None


class DockerClient:
    """The real client. Make it in the event loop. Close it when done."""

    def __init__(self, docker_host: str | None) -> None:
        self._docker_host = docker_host
        self._connector: aiohttp.TCPConnector | None = None
        if docker_host and docker_host.startswith(("tcp://", "http://")):
            self._connector = aiohttp.TCPConnector(socket_factory=_keepalive_socket)
        # aiodocker has no limit for the event stream, also with this value.
        self._docker = aiodocker.Docker(
            url=docker_host,
            connector=self._connector,
            timeout=aiohttp.ClientTimeout(total=CALL_SECONDS),
        )

    async def ping(self) -> None:
        # The proxy allows GET /version. aiodocker has no ping call.
        with _errors():
            await self._docker.version()
        await run_in_dns_thread(learn_docker_ips, self._docker_host)

    async def container_ids(self) -> list[str]:
        with _errors():
            containers = await self._docker.containers.list(all=True)
        return [container.id for container in containers]

    async def inspect(self, container_id: str) -> ContainerInfo:
        with _errors():
            data = await self._docker.containers.container(container_id).show()
        return container_info(data)

    async def stats(self, container_id: str) -> ContainerStats:
        # aiodocker has no one-shot option, so WT reads the response itself.
        params = {"stream": "false", "one-shot": "true"}
        with _errors():
            data = await self._docker._query_json(  # pyright: ignore[reportPrivateUsage]
                f"containers/{container_id}/stats",
                params=params,
                timeout=aiohttp.ClientTimeout(total=STATS_SECONDS),
            )
        return container_stats(data)

    def events(self) -> AsyncIterator[DockerEvent]:
        # Subscribe now, not at the first read: Docker keeps the events from this point.
        filters = json.dumps({"type": ["container"], "event": list(EVENT_ACTIONS)})
        subscriber = self._docker.events.subscribe(filters=filters)
        return self._read_events(subscriber)

    async def _read_events(self, subscriber: Any) -> AsyncIterator[DockerEvent]:
        try:
            while True:
                with _errors():
                    data: Mapping[str, Any] | None = await subscriber.get()
                if data is None:
                    return
                event = docker_event(data)
                if event is not None:
                    yield event
        finally:
            # stop() raises the error of the stream task, if it has one.
            with _errors():
                await self._docker.events.stop()

    async def logs(
        self,
        container_id: str,
        tail: int | None,
        since: datetime | None,
        follow: bool,
        until: datetime | None = None,
        tty: bool | None = None,
    ) -> AsyncGenerator[LogLine]:
        if tty is None:
            info = await self.inspect(container_id)
            container_id, tty = info.id, info.tty
        params: dict[str, str | int] = {
            "stdout": "1",
            "stderr": "1",
            "timestamps": "1",
            "follow": "1" if follow else "0",
            "tail": "all" if tail is None else str(tail),
        }
        if since is not None:
            params["since"] = f"{since.timestamp():.6f}"
        if until is not None:
            params["until"] = f"{until.timestamp():.6f}"
        # Docker applies `tail` before `until`: the two together can give no lines. So with
        # `until`, WT reads all lines and keeps the last ones.
        newest: deque[LogLine] | None = None
        if until is not None and tail is not None:
            params["tail"] = "all"
            newest = deque(maxlen=tail)
        decoder = LogDecoder(tty=tty)
        # A live log can be silent, and Docker can search a full log for a long time. The
        # last lines come at once, so there a long silence is a fault.
        can_be_silent = follow or params["tail"] == "all"
        timeout = aiohttp.ClientTimeout(
            sock_read=None if can_be_silent else CALL_SECONDS
        )
        # aiodocker drops the stream type of each line, so WT reads the raw response.
        query = self._docker._query(  # pyright: ignore[reportPrivateUsage]
            f"containers/{container_id}/logs", params=params, timeout=timeout
        )
        with _errors():
            async with query as response:
                try:
                    async for chunk in response.content.iter_any():
                        for line in decoder.feed(chunk):
                            if newest is None:
                                yield line
                            else:
                                newest.append(line)
                finally:
                    # aiodocker does not close the response. A stopped stream cannot go back to the pool.
                    response.close()
        rest = decoder.flush()
        if newest is not None:
            newest.extend(rest)
            rest = newest
        for line in rest:
            yield line

    async def close(self) -> None:
        await self._docker.close()
        if self._connector is not None:
            await self._connector.close()


def _keepalive_socket(addr_info: AddrInfoType) -> socket.socket:
    """A TCP socket with keepalive probes after 10 s with no data.

    Docker sends nothing on an idle event stream. When the socket proxy restarts, the old
    connection gets no close, so the stream waits for ever. A probe gets a reset (or no
    answer), and the stream fails in about 25 s.
    """
    family, type_, proto, _, _ = addr_info
    sock = socket.socket(family, type_, proto)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPIDLE, 10)
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL, 5)
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPCNT, 3)
    return sock
