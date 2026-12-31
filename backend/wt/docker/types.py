"""Pure Docker domain types, errors, protocol, and JSON payload parsers.

Kept separate from `wt.docker.client` so pure modules do not import `aiodocker` and
stay under full strict type checking.
"""

from collections.abc import AsyncGenerator, AsyncIterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, Protocol, get_args

from wt.docker.logs import LogLine
from wt.docker.parse import container_name, docker_time

# The container events that WT uses. kill, stop and oom: for the crash and
# out-of-memory alerts only.
EventAction = Literal["start", "die", "health_status", "destroy", "kill", "stop", "oom"]
EVENT_ACTIONS: tuple[EventAction, ...] = get_args(EventAction)


class DockerUnavailableError(Exception):
    """WT cannot talk to Docker (or the socket proxy)."""


class ContainerNotFoundError(Exception):
    pass


@dataclass(frozen=True)
class ContainerInfo:
    id: str
    # With no leading "/".
    name: str
    # The image reference from the container config, for example "nginx:1.27".
    image: str
    labels: Mapping[str, str]
    # created, running, paused, restarting, removing, exited or dead.
    state: str
    # healthy, unhealthy, starting, or none (no healthcheck).
    health: str
    tty: bool
    # The id of the image ("sha256:..."). A new id is a new version.
    image_id: str = ""
    # The DNS names (container name, aliases) and IP addresses on all its networks. The
    # backend URL of a Traefik route uses one of them.
    names: frozenset[str] = frozenset()
    ips: frozenset[str] = frozenset()


@dataclass(frozen=True)
class DockerEvent:
    action: EventAction
    container_id: str
    name: str
    time: datetime
    # healthy or unhealthy for health_status, else None.
    health: str | None
    # The exit code of a die event, else None.
    exit_code: int | None = None


@dataclass(frozen=True)
class ContainerStats:
    """The resource counters of a container at one time. All counters only go up
    (until the container restarts). A rate is the change between two samples.
    """

    # The time of the sample (Docker "read").
    time: datetime
    # CPU time of the container (ns), and of all CPUs of the host (ns).
    cpu_total: int
    system_cpu: int
    online_cpus: int
    # Memory (bytes). Used = usage - inactive_file (the same as `docker stats`).
    mem_usage: int
    mem_inactive_file: int
    # The memory limit of the container, or the host memory if it has no limit.
    mem_limit: int
    # Sums of all networks and all block devices (bytes).
    net_rx: int
    net_tx: int
    disk_read: int
    disk_write: int


class ContainerUnreadableError(Exception):
    """Docker works, but it cannot read this container (it is damaged or stuck)."""


class DockerApi(Protocol):
    async def ping(self) -> None: ...

    async def container_ids(self) -> list[str]:
        """The ids of all containers, also the stopped ones."""
        ...

    async def inspect(self, container_id: str) -> ContainerInfo: ...

    async def stats(self, container_id: str) -> ContainerStats:
        """One sample of the resource counters (one-shot: Docker does not wait 1 s)."""
        ...

    def events(self) -> AsyncIterator[DockerEvent]:
        """Container events. The iteration ends when the stream stops."""
        ...

    def logs(
        self,
        container_id: str,
        tail: int | None,
        since: datetime | None,
        follow: bool,
        until: datetime | None = None,
        tty: bool | None = None,
    ) -> AsyncGenerator[LogLine]:
        """Log lines, with timestamps. tail None: all lines. follow: wait for new lines.
        since and until: only the lines from `since` to `until` (both included).
        tty: the TTY flag of the container, if the caller knows it (then no inspect).
        """
        ...

    async def close(self) -> None: ...


def container_info(data: Mapping[str, Any]) -> ContainerInfo:
    """From GET /containers/{id}/json."""
    config: Mapping[str, Any] = data.get("Config") or {}
    state: Mapping[str, Any] = data.get("State") or {}
    health: Mapping[str, Any] = state.get("Health") or {}
    raw_labels: Mapping[str, str] = config.get("Labels") or {}
    settings: Mapping[str, Any] = data.get("NetworkSettings") or {}
    networks: Mapping[str, Mapping[str, Any] | None] = settings.get("Networks") or {}
    names: set[str] = set()
    ips: set[str] = set()
    for network in networks.values():
        if network:
            names.update(network.get("DNSNames") or ())
            names.update(network.get("Aliases") or ())
            if network.get("IPAddress"):
                ips.add(str(network["IPAddress"]))
    return ContainerInfo(
        id=str(data["Id"]),
        name=container_name(str(data.get("Name", ""))),
        image=str(config.get("Image", "")),
        labels=dict(raw_labels),
        state=str(state.get("Status", "")),
        health=str(health.get("Status", "none")),
        tty=bool(config.get("Tty", False)),
        image_id=str(data.get("Image", "")),
        names=frozenset(names),
        ips=frozenset(ips),
    )


def container_stats(data: Mapping[str, Any]) -> ContainerStats:
    """From GET /containers/{id}/stats. A missing value is 0."""
    cpu: Mapping[str, Any] = data.get("cpu_stats") or {}
    cpu_usage: Mapping[str, Any] = cpu.get("cpu_usage") or {}
    memory: Mapping[str, Any] = data.get("memory_stats") or {}
    memory_detail: Mapping[str, Any] = memory.get("stats") or {}
    networks: Mapping[str, Mapping[str, Any]] = data.get("networks") or {}
    blkio: Mapping[str, Any] = data.get("blkio_stats") or {}
    disk: list[Mapping[str, Any]] = blkio.get("io_service_bytes_recursive") or []
    # cgroup v2 has "inactive_file", cgroup v1 has "total_inactive_file".
    inactive = memory_detail.get(
        "inactive_file", memory_detail.get("total_inactive_file")
    )
    time = docker_time(str(data.get("read", "")))
    if time is None:
        raise ValueError(f"Not a Docker time: {data.get('read')!r}")
    net_rx = net_tx = 0
    for item in networks.values():
        net_rx += int(item.get("rx_bytes", 0))
        net_tx += int(item.get("tx_bytes", 0))
    disk_read = disk_write = 0
    for item in disk:
        op = str(item.get("op", "")).lower()
        if op == "read":
            disk_read += int(item.get("value", 0))
        elif op == "write":
            disk_write += int(item.get("value", 0))
    return ContainerStats(
        time=time,
        cpu_total=int(cpu_usage.get("total_usage", 0)),
        system_cpu=int(cpu.get("system_cpu_usage", 0)),
        online_cpus=int(cpu.get("online_cpus", 0)),
        mem_usage=int(memory.get("usage", 0)),
        mem_inactive_file=int(inactive or 0),
        mem_limit=int(memory.get("limit", 0)),
        net_rx=net_rx,
        net_tx=net_tx,
        disk_read=disk_read,
        disk_write=disk_write,
    )


def docker_event(data: Mapping[str, Any]) -> DockerEvent | None:
    """From an item of GET /events. None for events that WT does not use."""
    action, _, detail = str(data.get("Action", "")).partition(": ")
    if data.get("Type") != "container" or action not in EVENT_ACTIONS:
        return None
    actor: Mapping[str, Any] = data.get("Actor") or {}
    attributes: Mapping[str, Any] = actor.get("Attributes") or {}
    return DockerEvent(
        action=action,
        container_id=str(actor.get("ID", "")),
        name=str(attributes.get("name", "")),
        time=datetime.fromtimestamp(int(data.get("timeNano", 0)) / 1e9, UTC),
        health=detail if action == "health_status" else None,
        exit_code=_exit_code(attributes) if action == "die" else None,
    )


def _exit_code(attributes: Mapping[str, Any]) -> int | None:
    """The exitCode attribute of a die event. None if it is missing or not a number."""
    try:
        return int(attributes["exitCode"])
    except KeyError, TypeError, ValueError:
        return None
