"""The sampler: one poll gets the values of the VM and of the running containers.

In memory: the last counters (for the next delta) and the current values, which the API
shows. Each poll also adds its values to the current minute. At the first poll of a new
minute, WT saves the average of the last minute as `1m` rows and does the rollup that is due
(wt.metrics.store). Then it starts the check (the alerts) in its own task, so a slow check
does not stop the polls. While a check runs, WT starts no new check. After each poll WT
publishes `metrics {kind: current}`, after each save `metrics {kind: history}`.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session

from wt import clock
from wt.bus import Bus, Topic
from wt.db import local_containers
from wt.db.models import ContainerSample, MetricTier, VmSample
from wt.db.samples import minute_start, upsert_samples
from wt.docker.inventory import Inventory
from wt.docker.types import (
    ContainerNotFoundError,
    ContainerStats,
    DockerApi,
    DockerUnavailableError,
)
from wt.metrics.calc import ContainerValues, container_values, total
from wt.metrics.store import (
    Network,
    container_average,
    roll_up_metrics,
    vm_average,
)
from wt.metrics.vm import VmCounters, VmReadError, VmValues, read_vm, vm_values

log = logging.getLogger(__name__)

# The most Docker stats calls at the same time.
MAX_CALLS = 10


@dataclass
class _Minute:
    """The polls of one minute, before WT saves their average."""

    start: datetime
    vm: list[VmValues] = field(default_factory=list[VmValues])
    # The VM network (sum of the containers) of each poll.
    net: list[Network] = field(default_factory=list[Network])
    containers: dict[str, list[ContainerValues]] = field(
        default_factory=dict[str, list[ContainerValues]]
    )


class Sampler:
    def __init__(
        self,
        engine: Engine,
        inventory: Inventory,
        bus: Bus,
        data_dir: Path,
        root: Path = Path("/"),
        on_minute_saved: Callable[[int], Awaitable[None]] | None = None,
    ) -> None:
        self._engine = engine
        self._inventory = inventory
        self._bus = bus
        self._data_dir = data_dir
        self._root = root
        self._on_minute_saved = on_minute_saved
        # The running check. WT keeps a reference, so the task is not lost.
        self._check: asyncio.Task[None] | None = None
        self._last_vm: VmCounters | None = None
        self._last_stats: dict[str, ContainerStats] = {}
        self._minute: _Minute | None = None
        self._vm_error = ""
        # The current values, by container name. Only running, shown containers.
        self.containers: dict[str, ContainerValues] = {}
        self.vm: VmValues | None = None

    @property
    def cores(self) -> int:
        """The CPU cores of the VM. When WT cannot read the VM: the cores that the
        containers see (all containers of a VM see the same cores). 0 if none.
        """
        if self.vm is not None:
            return self.vm.cores
        return max((item.cpus for item in self.containers.values()), default=0)

    def vm_network(self) -> Network:
        """The VM network in and out (bytes/s): the sum of the containers."""
        values = self.containers.values()
        return (
            total(v.net_rx_bps for v in values),
            total(v.net_tx_bps for v in values),
        )

    async def poll(self, docker: DockerApi) -> bool:
        """Get all values once. False if Docker is not available (the VM values stay).

        A container that gives an error has no values. The others keep their values.
        """
        now = clock.now()
        start = minute_start(now)
        if self._minute is not None and self._minute.start != start:
            try:
                await asyncio.to_thread(_save, self._engine, self._minute, start)
            except SQLAlchemyError as error:
                # For example a full disk. The polls and the alerts must continue.
                log.error("Cannot save the metrics of the last minute: %s", error)
            self._bus.publish(Topic.METRICS, {"kind": "history"})
            self._minute = None
            if self._check is not None and not self._check.done():
                # One check at a time: then stop() stops all checks.
                log.debug("The last check still runs. No new check for this minute.")
            elif self._on_minute_saved is not None:
                self._check = asyncio.create_task(
                    self._run_check(self._on_minute_saved, self.cores)
                )
        minute = self._minute = self._minute or _Minute(start)

        docker_ok, _ = await asyncio.gather(
            self._poll_containers(docker),
            # The time of the read, not of the poll start: the save took some time.
            self._poll_vm(clock.now()),
        )

        if self.vm is not None:
            minute.vm.append(self.vm)
            minute.net.append(self.vm_network())
        for name, values in self.containers.items():
            minute.containers.setdefault(name, []).append(values)
        self._bus.publish(Topic.METRICS, {"kind": "current"})
        return docker_ok

    async def stop(self) -> None:
        """Stop the running check. WT calls it when it stops."""
        if self._check is not None:
            self._check.cancel()
            await asyncio.gather(self._check, return_exceptions=True)

    @staticmethod
    async def _run_check(check: Callable[[int], Awaitable[None]], cores: int) -> None:
        try:
            await check(cores)
        except Exception:
            # A failed check (for example the alerts) must not stop the metrics.
            log.exception("The check after the saved minute stopped with an error")

    async def _poll_containers(self, docker: DockerApi) -> bool:
        names = self._inventory.running_names()
        limit = asyncio.Semaphore(MAX_CALLS)
        # Container name -> its error.
        errors: dict[str, DockerUnavailableError] = {}

        async def one(name: str) -> ContainerStats | None:
            async with limit:
                try:
                    return await docker.stats(name)
                except ContainerNotFoundError:
                    return None  # Removed after the list.
                except DockerUnavailableError as error:
                    errors[name] = error
                    return None

        results = await asyncio.gather(*(one(name) for name in names))
        if errors and len(errors) == len(names):
            log.warning("Cannot get the container stats: %s", errors[names[0]])
            self.containers, self._last_stats = {}, {}
            return False
        for name, error in errors.items():
            log.warning("Cannot get the stats of %s: %s", name, error)
        stats = {
            name: item
            for name, item in zip(names, results, strict=True)
            if item is not None
        }
        self.containers = {
            name: container_values(self._last_stats.get(name), item)
            for name, item in stats.items()
        }
        # A stopped container has no last counters, so its next start has no delta.
        self._last_stats = stats
        return True

    async def _poll_vm(self, now: datetime) -> None:
        try:
            counters = await asyncio.to_thread(read_vm, self._root, self._data_dir, now)
        except VmReadError as error:
            if str(error) != self._vm_error:
                log.warning("Cannot read the VM values: %s", error)
                self._vm_error = str(error)
            self.vm = self._last_vm = None
            return
        self._vm_error = ""
        self.vm = vm_values(self._last_vm, counters)
        self._last_vm = counters


def _save(engine: Engine, minute: _Minute, now: datetime) -> None:
    """Save the averages of the minute as `1m` rows and any due rollup rows in one transaction."""
    with Session(engine) as session:
        if minute.vm:
            upsert_samples(
                session,
                VmSample,
                [vm_average(minute.vm, minute.net, MetricTier.MINUTE, minute.start)],
            )
        if minute.containers:
            ids = {row.name: row.id for row in local_containers(session)}
            upsert_samples(
                session,
                ContainerSample,
                [
                    container_average(
                        container_id, polls, MetricTier.MINUTE, minute.start
                    )
                    for name, polls in minute.containers.items()
                    if (container_id := ids.get(name)) is not None
                ],
            )
        roll_up_metrics(session, now)
        session.commit()
