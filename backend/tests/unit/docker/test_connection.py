"""Tests for wt.docker.connection (clock, FakeDocker)."""

import asyncio
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from datetime import timedelta

import pytest
from sqlalchemy import Engine
from sqlalchemy.exc import OperationalError
from sqlmodel import Session

from tests.factories import make_info
from tests.fake_docker import FakeDocker
from tests.wait import wait_until
from wt.bus import Bus, Subscription, Topic
from wt.clock import FakeClock
from wt.db import local_containers
from wt.docker import connection, events
from wt.docker import inventory as inventory_module
from wt.docker.connection import DockerState, keep_connected
from wt.docker.inventory import Inventory
from wt.docker.types import ContainerInfo, DockerEvent

pytestmark = pytest.mark.anyio

WEB = make_info(docker_id="id-1", health="healthy")


async def next_docker_state(subscription: Subscription) -> bool:
    message = await asyncio.wait_for(subscription.get(), timeout=1)
    return bool(message.data["connected"])


async def test_connects_after_two_failures_with_backoff(
    db_engine: Engine, clock: FakeClock
) -> None:
    fake = FakeDocker()
    fake.add(WEB)
    attempts = 0

    def make_client() -> FakeDocker:
        nonlocal attempts
        attempts += 1
        fake.fail = attempts <= 2
        return fake

    inventory, bus, state = Inventory(db_engine), Bus(), DockerState()
    subscription = bus.subscribe([Topic.DOCKER])
    start = clock.now()
    task = asyncio.create_task(keep_connected(make_client, inventory, bus, state))
    try:
        states = [await next_docker_state(subscription) for _ in range(4)]
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    assert states == [False, False, False, True]
    assert clock.now() - start == timedelta(seconds=1 + 2)
    assert state.connected is True
    assert inventory.get("web") is not None


async def test_stream_end_gives_disconnected_then_a_new_sync(
    db_engine: Engine, clock: FakeClock
) -> None:
    fake = FakeDocker()
    fake.add(WEB)
    inventory, bus, state = Inventory(db_engine), Bus(), DockerState()
    subscription = bus.subscribe([Topic.DOCKER])
    task = asyncio.create_task(keep_connected(lambda: fake, inventory, bus, state))
    try:
        assert await next_docker_state(subscription) is False
        assert await next_docker_state(subscription) is True

        fake.remove("id-1")
        fake.end_stream()

        assert await next_docker_state(subscription) is False
        assert await next_docker_state(subscription) is True
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    assert inventory.get("web") is None


async def test_backoff_stops_at_60_seconds(db_engine: Engine, clock: FakeClock) -> None:
    fake = FakeDocker()
    fake.fail = True
    inventory, bus, state = Inventory(db_engine), Bus(), DockerState()
    subscription = bus.subscribe([Topic.DOCKER])
    start = clock.now()
    task = asyncio.create_task(keep_connected(lambda: fake, inventory, bus, state))
    try:
        for _ in range(10):
            await next_docker_state(subscription)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    # 1 + 2 + 4 + 8 + 16 + 32 + 60 + 60 + 60 seconds before the 10th message.
    assert clock.now() - start == timedelta(seconds=243)
    assert state.connected is False


async def test_listener_gets_the_infos_after_each_sync(
    db_engine: Engine, clock: FakeClock
) -> None:
    fake = FakeDocker()
    fake.add(WEB)
    synced: list[list[str]] = []

    class Listener:
        def on_sync(self, infos: list[ContainerInfo]) -> None:
            synced.append([info.name for info in infos])

        def on_disconnect(self) -> None:
            return None

        async def on_event(self, event: DockerEvent) -> None:
            return None

    inventory, bus, state = Inventory(db_engine), Bus(), DockerState()
    subscription = bus.subscribe([Topic.DOCKER])
    task = asyncio.create_task(
        keep_connected(lambda: fake, inventory, bus, state, Listener())
    )
    try:
        while not await next_docker_state(subscription):
            pass
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    assert synced == [["web"]]


async def test_listener_gets_each_disconnect(
    db_engine: Engine, clock: FakeClock
) -> None:
    fake = FakeDocker()
    fake.add(WEB)
    calls: list[str] = []

    class Listener:
        def on_sync(self, infos: list[ContainerInfo]) -> None:
            calls.append("sync")

        def on_disconnect(self) -> None:
            calls.append("disconnect")

        async def on_event(self, event: DockerEvent) -> None:
            return None

    inventory, bus, state = Inventory(db_engine), Bus(), DockerState()
    subscription = bus.subscribe([Topic.DOCKER])
    task = asyncio.create_task(
        keep_connected(lambda: fake, inventory, bus, state, Listener())
    )
    try:
        assert await next_docker_state(subscription) is False
        assert await next_docker_state(subscription) is True
        fake.end_stream()
        assert await next_docker_state(subscription) is False
        assert await next_docker_state(subscription) is True
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    # WT starts with no connection.
    assert calls == ["disconnect", "sync", "disconnect", "sync"]


async def test_each_connect_is_logged(
    db_engine: Engine, clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    # The log shows "not available" at a failure, so it must also show the connect after it.
    fake = FakeDocker()
    attempts = 0

    def make_client() -> FakeDocker:
        nonlocal attempts
        attempts += 1
        fake.fail = attempts == 1
        return fake

    inventory, bus, state = Inventory(db_engine), Bus(), DockerState()
    subscription = bus.subscribe([Topic.DOCKER])
    caplog.set_level("INFO", logger="wt.docker.connection")
    task = asyncio.create_task(keep_connected(make_client, inventory, bus, state))
    try:
        while not await next_docker_state(subscription):
            pass
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    messages = [(r.levelname, r.getMessage()) for r in caplog.records]
    assert messages[0][0] == "WARNING"
    assert messages[1] == ("INFO", "Connected to Docker")


async def test_an_unexpected_error_sets_the_state_to_disconnected(
    db_engine: Engine, clock: FakeClock
) -> None:
    fake = FakeDocker()
    fake.add(WEB)

    class BrokenListener:
        def on_sync(self, infos: list[ContainerInfo]) -> None:
            return None

        def on_disconnect(self) -> None:
            return None

        async def on_event(self, event: DockerEvent) -> None:
            raise RuntimeError("listener failed")

    inventory, bus, state = Inventory(db_engine), Bus(), DockerState()
    subscription = bus.subscribe([Topic.DOCKER])
    task = asyncio.create_task(
        keep_connected(lambda: fake, inventory, bus, state, BrokenListener())
    )
    while not await next_docker_state(subscription):
        pass
    fake.emit(DockerEvent("die", "id-1", "web", clock.now(), None))

    with pytest.raises(RuntimeError, match="listener failed"):
        await asyncio.wait_for(task, timeout=2)
    assert state.connected is False
    assert await next_docker_state(subscription) is False


async def test_an_event_during_the_sync_is_not_lost(
    db_engine: Engine, clock: FakeClock
) -> None:
    db = make_info("db", docker_id="id-db")

    class StartDuringList(FakeDocker):
        """A container starts after Docker lists the containers, before the follow."""

        async def container_ids(self) -> list[str]:
            ids = await super().container_ids()
            if "id-db" not in self.containers:
                self.add(db)
                self.emit(DockerEvent("start", "id-db", "db", clock.now(), None))
            return ids

    fake = StartDuringList()
    fake.add(WEB)
    inventory, bus, state = Inventory(db_engine), Bus(), DockerState()
    subscription = bus.subscribe([Topic.CONTAINER])
    task = asyncio.create_task(keep_connected(lambda: fake, inventory, bus, state))
    try:
        message = await asyncio.wait_for(subscription.get(), timeout=1)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    assert message.data == {"name": "db"}
    assert inventory.get("db") is not None


@asynccontextmanager
async def connected_worker(
    engine: Engine, make_client: Callable[[], FakeDocker]
) -> AsyncGenerator[tuple[Subscription, Inventory, DockerState]]:
    """Run the worker. Start the test after the first connect."""
    inventory, bus, state = Inventory(engine), Bus(), DockerState()
    subscription = bus.subscribe([Topic.DOCKER])
    task = asyncio.create_task(keep_connected(make_client, inventory, bus, state))
    try:
        assert await next_docker_state(subscription) is False
        assert await next_docker_state(subscription) is True
        yield subscription, inventory, state
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize("stop", [FakeDocker.cut_stream, FakeDocker.end_stream])
async def test_a_long_stream_that_stops_connects_again_with_no_disconnect(
    db_engine: Engine,
    clock: FakeClock,
    caplog: pytest.LogCaptureFixture,
    stop: Callable[[FakeDocker], None],
) -> None:
    # The socket proxy cuts a stream with no event for 10 minutes. That is not a fault.
    caplog.set_level("INFO", logger="wt.docker.connection")
    fake = FakeDocker()
    fake.add(WEB)
    async with connected_worker(db_engine, lambda: fake) as (sub, inventory, state):
        clock.advance(60)
        start = clock.now()
        fake.remove("id-1")
        stop(fake)

        # "connected" again (the UI gets the new list), and no "disconnected" before it.
        assert await next_docker_state(sub) is True
        assert state.connected is True
        assert clock.now() == start
        assert inventory.get("web") is None

    assert [r.levelname for r in caplog.records] == ["INFO"] * 3


@pytest.mark.parametrize("stop", [FakeDocker.cut_stream, FakeDocker.end_stream])
async def test_a_short_stream_that_stops_is_a_fault(
    db_engine: Engine,
    clock: FakeClock,
    caplog: pytest.LogCaptureFixture,
    stop: Callable[[FakeDocker], None],
) -> None:
    # Else a stream that stops at once gives a loop with no wait.
    fake = FakeDocker()
    async with connected_worker(db_engine, lambda: fake) as (sub, _, _):
        clock.advance(59)
        start = clock.now()
        stop(fake)

        assert await next_docker_state(sub) is False
        assert await next_docker_state(sub) is True
        assert clock.now() - start == timedelta(seconds=1)

    assert [r.levelname for r in caplog.records if r.levelname != "INFO"] == ["WARNING"]


async def test_docker_that_is_gone_after_a_long_stream_gives_disconnected(
    db_engine: Engine, clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    fake = FakeDocker()
    async with connected_worker(db_engine, lambda: fake) as (sub, _, state):
        clock.advance(600)
        start = clock.now()
        fake.fail = True
        fake.cut_stream()

        assert await next_docker_state(sub) is False
        assert state.connected is False
        fake.fail = False
        # One failed connect at once, then the usual backoff.
        assert await next_docker_state(sub) is True
        assert clock.now() - start == timedelta(seconds=1)

    assert "Docker is not there (fake)" in caplog.text


async def test_docker_that_does_not_answer_after_a_long_stream_gives_disconnected(
    db_engine: Engine,
    clock: FakeClock,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The state must not stay "connected" while WT waits for an answer.
    monkeypatch.setattr(connection, "RECONNECT_LIMIT", 0.01)
    fake = FakeDocker()
    async with connected_worker(db_engine, lambda: fake) as (sub, _, state):
        clock.advance(600)
        fake.hang = asyncio.Event()
        fake.cut_stream()

        assert await next_docker_state(sub) is False
        assert state.connected is False
        assert "did not answer" in caplog.text

        # The next connect has no limit: a slow Docker can connect.
        await asyncio.sleep(0.05)  # noqa: TID251  (longer than the limit)
        fake.hang.set()
        assert await next_docker_state(sub) is True


async def test_wt_tries_again_to_read_a_container_that_docker_could_not_read(
    db_engine: Engine, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(events, "INCOMPLETE_RETRY", 0.05)
    fake = FakeDocker()
    fake.add(make_info("ok"))
    fake.add(WEB)
    fake.broken = {"id-1"}
    async with connected_worker(db_engine, lambda: fake) as (sub, inventory, state):
        assert inventory.running_names() == ["ok"]
        fake.broken = set()

        # WT stays "connected".
        assert await next_docker_state(sub) is True
        assert inventory.running_names() == ["ok", "web"]
        assert state.connected


async def test_wt_tries_again_to_save_a_new_container(
    db_engine: Engine, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The disk is full when the container starts. Later, the disk has space again."""

    def full_disk(_engine: Engine, _infos: list[ContainerInfo]) -> None:
        raise OperationalError("INSERT", {}, Exception("database or disk is full"))

    def saved_names() -> list[str]:
        with Session(db_engine) as session:
            return sorted(row.name for row in local_containers(session))

    monkeypatch.setattr(events, "INCOMPLETE_RETRY", 0.05)
    fake = FakeDocker()
    fake.add(make_info("ok"))
    async with connected_worker(db_engine, lambda: fake) as (sub, inventory, state):
        with monkeypatch.context() as patch:
            patch.setattr(inventory_module, "_save", full_disk)
            fake.add(WEB)
            fake.emit(DockerEvent("start", "id-1", "web", clock.now(), None))
            await wait_until(lambda: inventory.get("web") is not None)
        assert saved_names() == ["ok"]

        assert await next_docker_state(sub) is True
        assert saved_names() == ["ok", "web"]
        assert state.connected


async def test_wt_tries_again_to_read_a_new_container_after_its_start_event(
    db_engine: Engine, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(events, "INCOMPLETE_RETRY", 0.05)
    fake = FakeDocker()
    fake.add(make_info("ok"))
    async with connected_worker(db_engine, lambda: fake) as (sub, inventory, state):
        fake.broken = {"id-1"}
        fake.add(WEB)
        fake.emit(DockerEvent("start", "id-1", "web", clock.now(), None))
        await wait_until(lambda: inventory.incomplete)
        fake.broken = set()

        assert await next_docker_state(sub) is True
        assert inventory.running_names() == ["ok", "web"]
        assert state.connected
