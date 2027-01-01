"""Docker connection worker: connect, sync all, follow events, and connect again.

When Docker does not answer, WT publishes `docker` disconnected and waits with backoff
(1 s, doubles, max 60 s). After each connect it lists all containers again, because events
can be lost while the connection is down. It opens the event stream before the list, so an
event during the list is not lost.

The socket proxy cuts a stream that has no event for 10 minutes. This is not a fault. So
when a stream of 1 minute or more stops, WT connects again at once and stays "connected".
It is disconnected only if this connect fails. A shorter stream that stops is a fault.

When WT cannot read or save a container, it continues with the others. It connects again
after INCOMPLETE_RETRY (see follow_events), to try that container again.
"""

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import datetime

from wt import clock
from wt.bus import Bus, Topic
from wt.docker.events import DockerListener, follow_events
from wt.docker.inventory import INSPECT_SECONDS, Inventory
from wt.docker.types import (
    ContainerInfo,
    DockerApi,
    DockerEvent,
    DockerUnavailableError,
)

log = logging.getLogger(__name__)

FIRST_DELAY = 1.0
MAX_DELAY = 60.0
# A stream that is open for this time (seconds) worked. Its stop is not a fault.
LONG_STREAM = 60.0
# The max time (seconds) to connect again while WT still shows "connected". It must be
# longer than INSPECT_SECONDS: a stuck container is not a fault of Docker.
RECONNECT_LIMIT = INSPECT_SECONDS + 5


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
    """Run until WT stops it (task cancel). The listener gets each sync, event and
    disconnect (also the start of WT, and each try that fails).
    """

    def disconnected() -> None:
        _set(state, bus, connected=False)
        if listener is not None:
            listener.on_disconnect()

    disconnected()
    delay = FIRST_DELAY
    while True:
        client = make_client()
        opened: datetime | None = None
        reason = "The Docker event stream stopped"
        try:
            limit = RECONNECT_LIMIT if state.connected else None
            events, infos = await _connect(client, inventory, limit)
            opened = clock.now()
            if listener is not None:
                listener.on_sync(infos)
            log.info("Connected to Docker")
            _set(state, bus, connected=True)
            delay = FIRST_DELAY
            await follow_events(events, client, inventory, bus, listener)
        except TimeoutError:
            log.info("Connect again, to read and save all containers")
            continue
        except DockerUnavailableError as error:
            reason = f"Docker is not available: {error}"
        except Exception:
            # The worker stops. The UI must not show "connected" when the events stop.
            disconnected()
            raise
        finally:
            await client.close()
        age = (clock.now() - opened).total_seconds() if opened else 0.0
        if age >= LONG_STREAM:
            log.info("The Docker event stream stopped after %.0f s. Connect again", age)
            log.debug("%s", reason)
            continue
        log.warning("%s", reason)
        disconnected()
        await clock.sleep(delay)
        delay = min(delay * 2, MAX_DELAY)


async def _connect(
    client: DockerApi, inventory: Inventory, limit: float | None
) -> tuple[AsyncIterator[DockerEvent], list[ContainerInfo]]:
    """Open the event stream, then list all containers. Fail after `limit` seconds."""
    try:
        async with asyncio.timeout(limit):
            await client.ping()
            events = client.events()
            return events, await inventory.sync_all(client)
    except TimeoutError:
        raise DockerUnavailableError(f"Docker did not answer in {limit} s") from None


def _set(state: DockerState, bus: Bus, connected: bool) -> None:
    state.connected = connected
    bus.publish(Topic.DOCKER, {"connected": connected})
