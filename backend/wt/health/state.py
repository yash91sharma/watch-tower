"""Health state machine (pure). The time always comes from the caller.

Per container name: the flags `unhealthy` and `restart_loop`, and the crash alert. Each
Docker event can change a flag. Each flag change gives one state change (an `EventKind`),
which WT saves and sends as one notification. The state is kept by name, so that it
stays after a recreate.

Crash alert: a `die` with an exit code that is not 0 is a crash, if no `kill` or `stop`
came in the `MANUAL_WINDOW` before it (a manual stop). `crashes` gives the crashes with no
`start` in the wait of the container. The next `start` gives `CRASH_RECOVERED`. A `start`
before that gives `CRASH_RESTARTED` (the monitor counts them), but not in a restart loop,
which has its own alert.

Out-of-memory alert: an `oom` is an alert at once, also if Docker starts the container
again or the container continues to run (the kernel killed only a child process).
`oom_alert` gives one alert for each container in `OOM_QUIET`.

Start alert: WT saves which containers run (`run_flags`). When WT starts again, for example
after a server restart, the monitor uses `stopped` to find those that did not start.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from wt.db.models import EventKind
from wt.docker.types import ContainerInfo, DockerEvent

# A die this soon after a kill or stop is a manual stop (docker stop, compose down).
MANUAL_WINDOW = timedelta(seconds=60)
# After an out-of-memory alert, WT sends no more of them for the container for this time.
# One problem can kill many processes, and Docker sends one oom event for each.
OOM_QUIET = timedelta(hours=1)
# A stopped container counts as "does not run" only after this time. In a server restart,
# Docker stops all containers some seconds before WT, with the events of a manual stop. WT
# must not save these stops.
STOP_SETTLE = timedelta(minutes=2)


@dataclass
class RestartWindow:
    """Restarts of one container: `start` events that follow a `die`. A manual stop is no
    `die` here, so that the restarts of the admin do not count.

    N or more restarts in M minutes is a restart loop. The loop ends when no restart
    comes in M minutes.
    """

    restart_times: list[datetime] = field(default_factory=list[datetime])
    _died: bool = False

    def die(self) -> None:
        self._died = True

    def start(self, time: datetime) -> None:
        if self._died:
            self.restart_times.append(time)
            self._died = False

    def in_loop(self, now: datetime, count: int, window: timedelta) -> bool:
        """True if `count` or more restarts came in the last `window`."""
        self._drop_old(now, window)
        return len(self.restart_times) >= count

    def quiet(self, now: datetime, window: timedelta) -> bool:
        """True if no restart came in the last `window`."""
        self._drop_old(now, window)
        return not self.restart_times

    def _drop_old(self, now: datetime, window: timedelta) -> None:
        self.restart_times = [
            time for time in self.restart_times if now - time < window
        ]


@dataclass(frozen=True)
class Crash:
    """A crash with no restart in `wait`. The caller sends the `CRASHED` notification."""

    name: str
    exit_code: int
    oom: bool
    wait: timedelta


@dataclass
class _Container:
    docker_id: str
    unhealthy: bool = False
    restart_loop: bool = False
    window: RestartWindow = field(default_factory=RestartWindow)
    # True after start, false after die. The uptime check runs only while it runs.
    running: bool = False
    # The time of the first `run_flags` in which it did not run. A start clears it.
    stopped_at: datetime | None = None
    # The time of the last kill or stop. A start clears it.
    manual_at: datetime | None = None
    # An oom event came. The next die uses it.
    oom: bool = False
    # The time of the last out-of-memory alert.
    oom_alerted_at: datetime | None = None
    # The open crash: the time, the exit code and the OOM mark of its die.
    crashed_at: datetime | None = None
    exit_code: int = 0
    crash_oom: bool = False
    # True after `crashes` gave the crash, until the next start.
    crash_alerted: bool = False


class HealthState:
    def __init__(self) -> None:
        self._containers: dict[str, _Container] = {}

    def handle(
        self, event: DockerEvent, count: int, window: timedelta
    ) -> list[EventKind]:
        """Apply one event. Give the state changes (zero or more).

        `count` and `window` are N and M of the restart loop rule.
        """
        if event.action == "destroy":
            current = self._containers.get(event.name)
            if current is not None and current.docker_id == event.container_id:
                del self._containers[event.name]
            return []
        container = self._containers.setdefault(
            event.name, _Container(event.container_id)
        )
        container.docker_id = event.container_id
        match event.action:
            case "health_status":
                return self._health(container, event.health == "unhealthy")
            case "kill" | "stop":
                container.manual_at = event.time
                container.crashed_at = None
            case "oom" if container.crashed_at is not None:
                # Docker can send the oom some ms after the die.
                container.crash_oom = True
            case "oom":
                container.oom = True
            case "die":
                container.running = False
                self._die(container, event)
            case "start":
                return self._start(container, event.time, count, window)
            case _:
                pass
        return []

    def oom_alert(self, name: str, time: datetime) -> bool:
        """True if an oom event at `time` is an alert: the first one in `OOM_QUIET`."""
        container = self._containers.setdefault(name, _Container(""))
        last = container.oom_alerted_at
        if last is not None and time - last < OOM_QUIET:
            return False
        container.oom_alerted_at = time
        return True

    def running(self, name: str) -> bool:
        """True if the container runs (from its last start, die or inspect)."""
        container = self._containers.get(name)
        return container is not None and container.running

    def stopped(self, name: str) -> bool:
        """True if the container exists and does not run."""
        container = self._containers.get(name)
        return container is not None and not container.running

    def run_flags(self, now: datetime) -> dict[str, bool]:
        """Which containers run, to save them. Call it at each tick.

        A container that stopped less than `STOP_SETTLE` ago is not in the result. Also not
        a crash that waits for its alert: if WT restarts now, the start alert gives it.
        """
        flags: dict[str, bool] = {}
        for name, container in self._containers.items():
            if container.running:
                flags[name] = True
                continue
            container.stopped_at = container.stopped_at or now
            crash_waits = (
                container.crashed_at is not None and not container.crash_alerted
            )
            if not crash_waits and now - container.stopped_at >= STOP_SETTLE:
                flags[name] = False
        return flags

    def crashes(
        self, now: datetime, waits: Mapping[str, timedelta | None]
    ) -> list[Crash]:
        """Find the crashes with no start in the wait of their container. Each one once.

        `waits`: the wait of each container name. None or no key: the crash alert is off.
        """
        found: list[Crash] = []
        for name, container in self._containers.items():
            wait = waits.get(name)
            if (
                wait is None
                or container.crashed_at is None
                or container.crash_alerted
                or now - container.crashed_at < wait
            ):
                continue
            container.crash_alerted = True
            found.append(Crash(name, container.exit_code, container.crash_oom, wait))
        return found

    def baseline(self, infos: list[ContainerInfo]) -> None:
        """Set the state from inspect, with no change (at start and after a resync).

        The health comes from Docker. A restart loop stays, so that its end gives a change.
        A running container has no crash (WT did not see its start). Containers that are
        not in `infos` are removed.
        """
        containers: dict[str, _Container] = {}
        for info in infos:
            container = self._containers.get(info.name) or _Container(info.id)
            container.docker_id = info.id
            container.unhealthy = info.health == "unhealthy"
            container.running = info.state == "running"
            if info.state == "running":
                container.stopped_at = container.crashed_at = None
                container.crash_alerted = False
            containers[info.name] = container
        self._containers = containers

    def tick(self, now: datetime, window: timedelta) -> list[tuple[str, EventKind]]:
        """Find the restart loops that ended: no restart in the last `window`.

        No change for a container that does not run: it is not OK again.
        """
        changes: list[tuple[str, EventKind]] = []
        for name, container in self._containers.items():
            if container.restart_loop and container.window.quiet(now, window):
                container.restart_loop = False
                if container.running:
                    changes.append((name, EventKind.RECOVERED_LOOP))
        return changes

    def _die(self, container: _Container, event: DockerEvent) -> None:
        """Count the stop for the restart loop, and open a crash for an exit code that is
        not 0. Not for a manual stop.
        """
        oom, container.oom = container.oom, False
        manual = (
            container.manual_at is not None
            and event.time - container.manual_at <= MANUAL_WINDOW
        )
        if manual:
            return
        container.window.die()
        if event.exit_code in (None, 0):
            return
        container.crashed_at = event.time
        container.exit_code = event.exit_code
        container.crash_oom = oom

    def _start(
        self, container: _Container, time: datetime, count: int, window: timedelta
    ) -> list[EventKind]:
        changes: list[EventKind] = []
        crashed = container.crashed_at is not None
        container.manual_at = container.crashed_at = container.stopped_at = None
        container.running = True
        container.oom = False
        if container.crash_alerted:
            container.crash_alerted = crashed = False
            changes.append(EventKind.CRASH_RECOVERED)
        container.window.start(time)
        if not container.restart_loop and container.window.in_loop(time, count, window):
            container.restart_loop = True
            changes.append(EventKind.RESTART_LOOP)
        if crashed and not container.restart_loop:
            changes.append(EventKind.CRASH_RESTARTED)
        return changes

    def _health(self, container: _Container, unhealthy: bool) -> list[EventKind]:
        if unhealthy == container.unhealthy:
            return []
        container.unhealthy = unhealthy
        return [EventKind.BECAME_UNHEALTHY if unhealthy else EventKind.RECOVERED_HEALTH]
