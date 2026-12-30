"""Tests for the messages that wait when WT stops: they must not get lost."""

import asyncio
import json
import socket
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
import respx
from fakes.push.crypto import decrypt_aes128gcm, make_subscriber
from sqlalchemy import Engine
from sqlmodel import Session, col, select

from tests.fake_docker import FakeDocker
from tests.wait import wait_until
from wt.alerts.monitor import AlertMonitor
from wt.bus import Bus
from wt.clock import FakeClock, now
from wt.config import Env, Settings, save_settings
from wt.context import AppContext
from wt.db.engine import create_db_engine
from wt.db.models import EventKind, MetricTier, Notification, ResourceAlert, VmSample
from wt.db.samples import MINUTE
from wt.docker.inventory import Inventory
from wt.docker.types import DockerEvent
from wt.main import create_app, health_worker
from wt.notify.dispatch import notify_health, notify_health_at_stop
from wt.notify.push import save_subscription
from wt.notify.queue import PushQueue

pytestmark = pytest.mark.anyio

LLM_URL = "http://llm.example.com:11434"
PUSH_URL = "http://push.test:8000"
ENDPOINT = f"{PUSH_URL}/sub/1"
ENV = Env(data_dir=Path("."), push_test_url=PUSH_URL)
SETTINGS = Settings(llm_url=LLM_URL, llm_model="m")


class Server:
    """A fake LLM that does not answer, and a fake push server."""

    def __init__(self) -> None:
        self.private, self.public, self.auth = make_subscriber()
        self.llm_calls = 0
        self.push_hangs = False
        self.titles: list[str] = []

    async def llm(self, _: httpx.Request) -> httpx.Response:
        self.llm_calls += 1
        await asyncio.Event().wait()
        raise AssertionError

    async def push(self, request: httpx.Request) -> httpx.Response:
        if self.push_hangs:
            await asyncio.Event().wait()
        payload = json.loads(
            decrypt_aes128gcm(request.content, self.private, self.auth)
        )
        self.titles.append(payload["title"])
        return httpx.Response(201)


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[Server]:
    def resolve(
        host: str, port: object, *args: object, **kwargs: object
    ) -> list[tuple[int, int, int, str, tuple[str, int]]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("172.18.0.4", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    server = Server()
    router = respx.mock(assert_all_called=False)
    router.post(f"{LLM_URL}/v1/chat/completions").mock(side_effect=server.llm)
    router.post(ENDPOINT).mock(side_effect=server.push)
    router.start()
    yield server
    router.stop()


def subscribe(engine: Engine, server: Server) -> None:
    save_subscription(engine, ENDPOINT, server.public, server.auth, "Pixel", None)


def bell(engine: Engine) -> list[tuple[str, str]]:
    with Session(engine) as session:
        rows = session.exec(select(Notification).order_by(col(Notification.id)))
        return [(row.title, row.body) for row in rows]


async def cancel(task: asyncio.Task[None]) -> None:
    task.cancel()
    async with asyncio.timeout(5):
        with pytest.raises(asyncio.CancelledError):
            await task


async def test_a_health_message_that_waits_for_the_llm_gets_the_fixed_text(
    db_engine: Engine, clock: FakeClock, server: Server
) -> None:
    subscribe(db_engine, server)
    save_settings(db_engine, SETTINGS)
    task = asyncio.create_task(
        notify_health(
            "web",
            EventKind.CRASHED,
            PushQueue(db_engine, ENV),
            db_engine,
            ENV,
            detail="Exit code 1.",
            docker_factory=FakeDocker,
        )
    )
    await wait_until(lambda: server.llm_calls == 1)

    await cancel(task)

    assert bell(db_engine) == [("web crashed", "Exit code 1.")]
    assert server.titles == ["web crashed"]


async def test_a_slow_push_server_does_not_hold_the_stop(
    db_engine: Engine,
    clock: FakeClock,
    server: Server,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr("wt.notify.dispatch.STOP_SECONDS", 0.05)
    subscribe(db_engine, server)
    server.push_hangs = True

    async with asyncio.timeout(5):
        await notify_health_at_stop(
            [("a", EventKind.CRASHED, None), ("b", EventKind.DOWN, "HTTP 502")],
            PushQueue(db_engine, ENV),
            db_engine,
        )

    # The bell has all messages, also with no push.
    assert bell(db_engine) == [("a crashed", "a crashed"), ("b is down", "HTTP 502")]
    assert "WT stops. It did not send all push messages." in caplog.text


async def test_wt_sends_all_waiting_health_messages_when_it_stops(
    tmp_path: Path, server: Server
) -> None:
    env = Env(data_dir=tmp_path, push_test_url=PUSH_URL)
    app = create_app(env, workers=[health_worker])
    async with app.router.lifespan_context(app):
        ctx: AppContext = app.state.ctx
        subscribe(ctx.engine, server)
        save_settings(ctx.engine, SETTINGS)
        for name in ("a", "b", "c"):
            await ctx.health.on_event(
                DockerEvent("health_status", name, name, now(), "unhealthy")
            )
        await wait_until(lambda: server.llm_calls == 1)

    titles = ["a is unhealthy", "b is unhealthy", "c is unhealthy"]
    engine = create_db_engine(tmp_path)
    assert [title for title, _ in bell(engine)] == titles
    engine.dispose()
    assert server.titles == titles


async def test_an_alert_that_waits_for_the_llm_gets_the_fixed_text(
    db_engine: Engine, clock: FakeClock, server: Server
) -> None:
    subscribe(db_engine, server)
    with Session(db_engine) as session:
        for minute in range(1, 6):
            session.add(
                VmSample(
                    host_id=1,
                    tier=MetricTier.MINUTE,
                    time=clock.now() - minute * MINUTE,
                    cpu_percent=5.0,
                    mem_used=1,
                    mem_total=100,
                    swap_used=0,
                    swap_total=0,
                    load_1=0.1,
                    load_5=0.1,
                    load_15=0.1,
                    disk_used=95,
                    disk_total=100,
                    disk_read_bps=0.0,
                    disk_write_bps=0.0,
                    net_rx_bps=0.0,
                    net_tx_bps=0.0,
                )
            )
        session.commit()
    monitor = AlertMonitor(
        db_engine,
        ENV,
        PushQueue(db_engine, ENV),
        Inventory(db_engine),
        Bus(),
        FakeDocker,
        SETTINGS,
    )
    task = asyncio.create_task(monitor.evaluate(cores=4))
    await wait_until(lambda: server.llm_calls == 1)

    await cancel(task)

    with Session(db_engine) as session:
        alert = session.exec(select(ResourceAlert)).one()
    assert alert.notified_at is not None
    assert not alert.llm_used
    assert bell(db_engine) == [(alert.title, alert.message)]
    assert server.titles == [alert.title]
