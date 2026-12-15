"""Docker connection worker: connect, sync all, follow events, and connect again.

When the stream stops or Docker does not answer, WT publishes `docker` disconnected and
waits with backoff (1 s, doubles, max 60 s). After each connect it lists all containers
again, because events can be lost while the connection is down. It opens the event
stream before the list, so an event during the list is not lost.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass

from wt import clock
from wt.bus import Bus, Topic
from wt.docker.events import DockerListener, follow_events
from wt.docker.inventory import Inventory
from wt.docker.types import DockerApi, DockerUnavailableError

log = logging.getLogger(__name__)

FIRST_DELAY = 1.0
MAX_DELAY = 60.0


@dataclass
class DockerState:
    """The current connection state. A new SSE client gets it first."""

    connected: bool = False


async def keep_connected(
    make_client: Callable[[], DockerApi],
    inventory: Inventory,
    bus: Bus,
    state: DockerState,
    listener: DockerListener | None = None,
) -> None:
    """Run until WT stops it (task cancel). The listener gets each sync and event."""
    _set(state, bus, connected=False)
    delay = FIRST_DELAY
    while True:
        client = make_client()
        try:
            await client.ping()
            events = client.events()
            infos = await inventory.sync_all(client)
            if listener is not None:
                listener.on_sync(infos)
            log.info("Connected to Docker")
            _set(state, bus, connected=True)
            delay = FIRST_DELAY
            await follow_events(events, client, inventory, bus, listener)
            log.warning("The Docker event stream stopped")
        except DockerUnavailableError as error:
            log.warning("Docker is not available: %s", error)
        except Exception:
            # The worker stops. The UI must not show "connected" when the events stop.
            _set(state, bus, connected=False)
            raise
        finally:
            await client.close()
        _set(state, bus, connected=False)
        await clock.sleep(delay)
        delay = min(delay * 2, MAX_DELAY)


def _set(state: DockerState, bus: Bus, connected: bool) -> None:
    state.connected = connected
    bus.publish(Topic.DOCKER, {"connected": connected})
