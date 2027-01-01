"""Events worker: keep the inventory up to date from the Docker events stream."""

import asyncio
import logging
from collections.abc import AsyncIterator
from typing import Protocol

from wt.bus import Bus, Topic
from wt.docker.inventory import Inventory, read_container
from wt.docker.types import (
    ContainerInfo,
    ContainerNotFoundError,
    ContainerUnreadableError,
    DockerApi,
    DockerEvent,
    EventAction,
)

log = logging.getLogger(__name__)

# The events that do not change the container state (for the crash and
# out-of-memory alerts only).
STATE_SAME_ACTIONS: frozenset[EventAction] = frozenset({"kill", "stop", "oom"})
# The time (seconds) to the next try to read or save the containers of an incomplete
# inventory.
INCOMPLETE_RETRY = 300.0


class DockerListener(Protocol):
    """Gets each sync, each event and each disconnect directly (the health monitor)."""

    def on_sync(self, infos: list[ContainerInfo]) -> None: ...

    def on_disconnect(self) -> None: ...

    async def on_event(self, event: DockerEvent) -> None: ...


async def handle_event(
    event: DockerEvent,
    docker: DockerApi,
    inventory: Inventory,
    bus: Bus,
    listener: DockerListener | None = None,
) -> None:
    """Update the inventory for one event. Publish `container` if a container changed.

    The listener gets the event, but not for excluded containers.
    """
    if event.action in STATE_SAME_ACTIONS:
        # The container state does not change: no inspect. Only for watched containers.
        if listener is not None and inventory.get(event.name) is not None:
            await listener.on_event(event)
        return
    if event.action == "destroy":
        if inventory.remove(event.name, event.container_id):
            bus.publish(Topic.CONTAINER, {"name": event.name})
    else:
        try:
            info = await read_container(docker, event.container_id)
        except ContainerNotFoundError:
            log.debug("Container %s is gone before the inspect", event.name)
            return
        except ContainerUnreadableError:
            inventory.incomplete = True
            # The crash alert must still work. Only for watched containers.
            if not inventory.apply_event(event):
                return
        else:
            if await inventory.update(info) is None:
                return
        bus.publish(Topic.CONTAINER, {"name": event.name})
    if listener is not None:
        await listener.on_event(event)


async def follow_events(
    events: AsyncIterator[DockerEvent],
    docker: DockerApi,
    inventory: Inventory,
    bus: Bus,
    listener: DockerListener | None = None,
) -> None:
    """Handle the events of an open stream (`docker.events()`) until it stops.

    Raises TimeoutError INCOMPLETE_RETRY after the inventory becomes incomplete.
    """
    loop = asyncio.get_running_loop()
    async with asyncio.timeout(
        INCOMPLETE_RETRY if inventory.incomplete else None
    ) as limit:
        async for event in events:
            await handle_event(event, docker, inventory, bus, listener)
            if inventory.incomplete and limit.when() is None:
                limit.reschedule(loop.time() + INCOMPLETE_RETRY)
