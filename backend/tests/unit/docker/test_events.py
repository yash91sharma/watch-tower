"""Tests for wt.docker.events with FakeDocker."""

from dataclasses import replace
from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine

from tests.factories import make_info
from tests.fake_docker import FakeDocker
from wt.bus import Bus, Message, Topic
from wt.docker.events import follow_events, handle_event
from wt.docker.inventory import Inventory
from wt.docker.types import ContainerInfo, DockerEvent, EventAction

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 1, 1, tzinfo=UTC)
WEB = make_info(docker_id="id-1", health="healthy")


def event(
    action: EventAction, docker_id: str = "id-1", health: str | None = None
) -> DockerEvent:
    return DockerEvent(action, docker_id, "web", T0, health)


async def test_start_event_updates_the_inventory_and_publishes(
    db_engine: Engine,
) -> None:
    docker, inventory, bus = FakeDocker(), Inventory(db_engine), Bus()
    docker.add(WEB)
    subscription = bus.subscribe()

    await handle_event(event("start"), docker, inventory, bus)

    live = inventory.get("web")
    assert live is not None
    assert live.state == "running"
    assert await subscription.get() == Message(Topic.CONTAINER, {"name": "web"})


async def test_health_event_reads_the_new_health(db_engine: Engine) -> None:
    docker, inventory, bus = FakeDocker(), Inventory(db_engine), Bus()
    docker.add(WEB)
    await inventory.sync_all(docker)
    docker.add(replace(WEB, health="unhealthy"))

    await handle_event(
        event("health_status", health="unhealthy"), docker, inventory, bus
    )

    live = inventory.get("web")
    assert live is not None
    assert live.health == "unhealthy"


async def test_destroy_removes_the_container_and_publishes(db_engine: Engine) -> None:
    docker, inventory, bus = FakeDocker(), Inventory(db_engine), Bus()
    docker.add(WEB)
    await inventory.sync_all(docker)
    subscription = bus.subscribe()

    await handle_event(event("destroy"), docker, inventory, bus)

    assert inventory.get("web") is None
    assert await subscription.get() == Message(Topic.CONTAINER, {"name": "web"})


async def test_destroy_with_an_old_docker_id_keeps_the_new_container(
    db_engine: Engine,
) -> None:
    docker, inventory, bus = FakeDocker(), Inventory(db_engine), Bus()
    docker.add(replace(WEB, id="id-new"))
    await inventory.sync_all(docker)
    subscription = bus.subscribe()

    await handle_event(event("destroy", docker_id="id-old"), docker, inventory, bus)

    live = inventory.get("web")
    assert live is not None
    assert live.docker_id == "id-new"
    assert subscription.empty()


async def test_event_for_a_container_that_is_gone_is_skipped(db_engine: Engine) -> None:
    docker, inventory, bus = FakeDocker(), Inventory(db_engine), Bus()
    subscription = bus.subscribe()

    await handle_event(event("die"), docker, inventory, bus)

    assert subscription.empty()


async def test_event_for_an_excluded_container_publishes_nothing(
    db_engine: Engine,
) -> None:
    docker, inventory, bus = FakeDocker(), Inventory(db_engine), Bus()
    docker.add(replace(WEB, labels={"wt.enable": "false"}))
    subscription = bus.subscribe()

    await handle_event(event("start"), docker, inventory, bus)

    assert subscription.empty()


async def test_follow_events_handles_events_until_the_stream_ends(
    db_engine: Engine,
) -> None:
    docker, inventory, bus = FakeDocker(), Inventory(db_engine), Bus()
    docker.add(WEB)
    events = docker.events()
    docker.emit(event("start"))
    docker.emit(event("die"))
    docker.end_stream()
    subscription = bus.subscribe()

    await follow_events(events, docker, inventory, bus)

    assert [(await subscription.get()).data for _ in range(2)] == [{"name": "web"}] * 2


class RecordingListener:
    def __init__(self) -> None:
        self.synced: list[list[ContainerInfo]] = []
        self.events: list[DockerEvent] = []

    def on_sync(self, infos: list[ContainerInfo]) -> None:
        self.synced.append(infos)

    async def on_event(self, event: DockerEvent) -> None:
        self.events.append(event)


async def test_listener_gets_events_but_not_for_excluded_containers(
    db_engine: Engine,
) -> None:
    docker, inventory, bus = FakeDocker(), Inventory(db_engine), Bus()
    docker.add(WEB)
    docker.add(replace(WEB, id="id-2", name="secret", labels={"wt.enable": "false"}))
    listener = RecordingListener()

    await handle_event(event("start"), docker, inventory, bus, listener)
    await handle_event(
        DockerEvent("start", "id-2", "secret", T0, None),
        docker,
        inventory,
        bus,
        listener,
    )
    await handle_event(event("destroy"), docker, inventory, bus, listener)

    assert [(item.action, item.name) for item in listener.events] == [
        ("start", "web"),
        ("destroy", "web"),
    ]


@pytest.mark.parametrize("action", ["kill", "stop", "oom"])
async def test_kill_stop_and_oom_go_to_the_listener_with_no_inspect(
    db_engine: Engine, action: EventAction
) -> None:
    synced, inventory, bus = FakeDocker(), Inventory(db_engine), Bus()
    synced.add(WEB)
    await inventory.sync_all(synced)
    # An empty Docker: an inspect finds no container, so the event would be skipped.
    docker = FakeDocker()
    subscription = bus.subscribe()
    listener = RecordingListener()

    await handle_event(event(action), docker, inventory, bus, listener)

    assert [item.action for item in listener.events] == [action]
    # The container state does not change, so no `container` message.
    assert subscription.empty()


async def test_kill_of_a_container_that_wt_does_not_watch_is_skipped(
    db_engine: Engine,
) -> None:
    docker, inventory, bus = FakeDocker(), Inventory(db_engine), Bus()
    listener = RecordingListener()

    await handle_event(event("kill"), docker, inventory, bus, listener)

    assert listener.events == []
