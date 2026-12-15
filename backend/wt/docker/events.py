"""Events worker: keep the inventory up to date from the Docker events stream."""

import logging
from collections.abc import AsyncIterator
from typing import Protocol

from wt.bus import Bus, Topic
from wt.docker.inventory import Inventory
from wt.docker.types import (
    ContainerInfo,
    ContainerNotFoundError,
    DockerApi,
    DockerEvent,
    EventAction,
)

log = logging.getLogger(__name__)

# The events that do not change the container state (for the crash alert only).
STATE_SAME_ACTIONS: frozenset[EventAction] = frozenset({"kill", "stop", "oom"})


class DockerListener(Protocol):
    """Gets each sync and each event directly (the health monitor)."""

    def on_sync(self, infos: list[ContainerInfo]) -> None: ...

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
            info = await docker.inspect(event.container_id)
        except ContainerNotFoundError:
            log.debug("Container %s is gone before the inspect", event.name)
            return
        if await inventory.update(info) is None:
            return
        bus.publish(Topic.CONTAINER, {"name": info.name})
    if listener is not None:
        await listener.on_event(event)


async def follow_events(
    events: AsyncIterator[DockerEvent],
    docker: DockerApi,
    inventory: Inventory,
    bus: Bus,
    listener: DockerListener | None = None,
) -> None:
    """Handle the events of an open stream (`docker.events()`) until it stops."""
    async for event in events:
        await handle_event(event, docker, inventory, bus, listener)
