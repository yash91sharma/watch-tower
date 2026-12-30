"""Tests for wt.main: app, lifespan, workers and proxy headers."""

import asyncio
from datetime import datetime
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI, Request
from sqlmodel import Session

from tests.factories import make_info
from tests.fake_docker import FakeDocker
from wt import clock, main
from wt.bus import Topic
from wt.clock import FakeClock
from wt.config import Env
from wt.context import AppContext, Worker
from wt.db.models import Host
from wt.main import WORKER_RESTART_SECONDS, create_app
from wt.versions.check import CheckRunner


def make_env(tmp_path: Path) -> Env:
    return Env(data_dir=tmp_path)


@pytest.mark.anyio
async def test_lifespan_starts_and_stops_workers(tmp_path: Path) -> None:
    started: list[str] = []
    stopped: list[str] = []

    def make_worker(name: str) -> Worker:
        async def worker(ctx: AppContext) -> None:
            started.append(name)
            try:
                await asyncio.Event().wait()
            finally:
                stopped.append(name)

        return worker

    app = create_app(make_env(tmp_path), workers=[make_worker("a"), make_worker("b")])
    tasks_before = asyncio.all_tasks()

    async with app.router.lifespan_context(app):
        await clock.sleep(0)  # Let the workers start.
        assert sorted(started) == ["a", "b"]

    assert sorted(stopped) == ["a", "b"]
    assert asyncio.all_tasks() == tasks_before


@pytest.mark.anyio
async def test_a_crashed_worker_is_logged_and_others_run(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    other_running = asyncio.Event()

    async def crash(ctx: AppContext) -> None:
        raise RuntimeError("boom")

    async def other(ctx: AppContext) -> None:
        other_running.set()
        await asyncio.Event().wait()

    app = create_app(make_env(tmp_path), workers=[crash, other])

    async with app.router.lifespan_context(app):
        await other_running.wait()
        await clock.sleep(0)  # Let the crash finish.

    assert "Worker crash stopped with an error" in caplog.text
    assert "boom" in caplog.text


@pytest.mark.anyio
async def test_lifespan_opens_the_db(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    app = create_app(make_env(tmp_path), workers=[])

    async with app.router.lifespan_context(app):
        ctx: AppContext = app.state.ctx
        assert ctx.bus.subscriber_count == 0
        assert ctx.setup_token.value is not None
        with Session(ctx.engine) as session:
            assert session.get(Host, 1) is not None

    assert (tmp_path / "wt.db").exists()
    assert "WT_SECRET_KEY is not set" in caplog.text


@pytest.mark.anyio
async def test_lifespan_stops_an_active_check_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A run must not use the DB after the shutdown closes it.
    started = asyncio.Event()

    async def hang(self: CheckRunner, *_args: object) -> None:
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(CheckRunner, "_run", hang)
    app = create_app(make_env(tmp_path), workers=[])
    tasks_before = asyncio.all_tasks()

    async with app.router.lifespan_context(app):
        ctx: AppContext = app.state.ctx
        ctx.checker.start(None)
        await asyncio.wait_for(started.wait(), timeout=5)

    assert not ctx.checker.running
    assert asyncio.all_tasks() == tasks_before


def add_client_route(app: FastAPI) -> None:
    """Test-only route: gives the client IP and the scheme that WT sees."""

    async def client(request: Request) -> dict[str, str | None]:
        host = request.client.host if request.client else None
        return {"host": host, "scheme": request.url.scheme}

    app.add_api_route("/test/client", client)


async def get_client(app: FastAPI, client_ip: str, headers: dict[str, str]) -> object:
    transport = httpx.ASGITransport(app=app, client=(client_ip, 1234))
    async with httpx.AsyncClient(transport=transport, base_url="http://wt") as http:
        response = await http.get("/test/client", headers=headers)
    return response.json()


FORWARDED = {"X-Forwarded-For": "203.0.113.7", "X-Forwarded-Proto": "https"}


@pytest.mark.anyio
@pytest.mark.parametrize("client_ip", ["127.0.0.1", "172.18.0.2", "10.0.0.9"])
async def test_forwarded_headers_are_ignored(tmp_path: Path, client_ip: str) -> None:
    app = create_app(make_env(tmp_path), workers=[])
    add_client_route(app)

    result = await get_client(app, client_ip, FORWARDED)

    assert result == {"host": client_ip, "scheme": "http"}


@pytest.mark.anyio
async def test_docker_worker_connects_and_fills_the_inventory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeDocker()
    fake.add(make_info(docker_id="id-1", health="healthy"))

    def make_client(docker_host: str | None) -> FakeDocker:
        return fake

    monkeypatch.setattr(main, "DockerClient", make_client)
    app = create_app(make_env(tmp_path), workers=[main.docker_worker])

    async with app.router.lifespan_context(app):
        ctx: AppContext = app.state.ctx
        with ctx.bus.subscribe([Topic.DOCKER]) as subscription:
            while ctx.docker_state.connected is False:
                await subscription.get()
        assert ctx.inventory.get("web") is not None


@pytest.mark.anyio
async def test_scheduler_worker_starts_after_the_first_docker_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Before the first sync the inventory is empty: a check then checks no container.
    started = asyncio.Event()

    async def run_scheduler(runner: object, engine: object) -> None:
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(main, "run_scheduler", run_scheduler)
    app = create_app(make_env(tmp_path), workers=[main.scheduler_worker])

    async with app.router.lifespan_context(app):
        ctx: AppContext = app.state.ctx
        for _ in range(5):
            await clock.sleep(0)
        assert not started.is_set()

        await ctx.inventory.sync_all(FakeDocker())
        await asyncio.wait_for(started.wait(), timeout=5)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("worker", "target"),
    [
        (main.cleanup_worker, "wt.db.cleanup.run"),
        (main.health_worker, "wt.main.run_health"),
        (main.alerts_worker, "wt.main.run_alerts"),
        (main.push_worker, "wt.notify.queue.PushQueue.run"),
    ],
)
async def test_worker_calls_its_loop(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    worker: Worker,
    target: str,
) -> None:
    called = asyncio.Event()

    async def loop(*args: object) -> None:
        called.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(target, loop)
    app = create_app(make_env(tmp_path), workers=[worker])

    async with app.router.lifespan_context(app):
        await asyncio.wait_for(called.wait(), timeout=5)


@pytest.mark.anyio
async def test_metrics_worker_starts_after_the_first_docker_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = asyncio.Event()
    args: list[object] = []

    async def run_metrics(*given: object) -> None:
        args.extend(given)
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(main, "run_metrics", run_metrics)
    app = create_app(make_env(tmp_path), workers=[main.metrics_worker])

    async with app.router.lifespan_context(app):
        ctx: AppContext = app.state.ctx
        for _ in range(5):
            await clock.sleep(0)
        assert not started.is_set()

        await ctx.inventory.sync_all(FakeDocker())
        await asyncio.wait_for(started.wait(), timeout=5)
        assert args == [ctx.sampler.poll, ctx.docker_factory, ctx.engine, ctx.bus]


def test_the_metrics_worker_is_one_of_the_workers() -> None:
    assert main.metrics_worker in main.WORKERS


@pytest.mark.anyio
async def test_a_crashed_worker_starts_again_after_a_delay(
    tmp_path: Path, clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    starts: list[datetime] = []
    running_again = asyncio.Event()

    async def flaky(ctx: AppContext) -> None:
        starts.append(clock.now())
        if len(starts) == 1:
            raise RuntimeError("boom")
        running_again.set()
        await asyncio.Event().wait()

    app = create_app(make_env(tmp_path), workers=[flaky])

    async with app.router.lifespan_context(app):
        await asyncio.wait_for(running_again.wait(), 5)

    assert (starts[1] - starts[0]).total_seconds() == WORKER_RESTART_SECONDS == 60
    assert (
        "Worker flaky stopped with an error. WT starts it again in 60 s" in caplog.text
    )


@pytest.mark.anyio
async def test_a_worker_that_returns_does_not_start_again(
    tmp_path: Path, clock: FakeClock
) -> None:
    starts = 0

    async def once(ctx: AppContext) -> None:
        nonlocal starts
        starts += 1

    app = create_app(make_env(tmp_path), workers=[once])

    async with app.router.lifespan_context(app):
        for _ in range(5):
            await clock.sleep(WORKER_RESTART_SECONDS)

    assert starts == 1


class _Step:
    """A fake log reader and alert monitor: it writes each call in `calls`."""

    def __init__(self, calls: list[str], fail: bool = False) -> None:
        self.calls = calls
        self.fail = fail

    async def collect(self) -> None:
        self.calls.append("collect")
        if self.fail:
            raise RuntimeError("broken")

    async def evaluate(self, cores: int) -> None:
        self.calls.append(f"evaluate {cores}")


@pytest.mark.anyio
@pytest.mark.parametrize("fail", [False, True])
async def test_the_minute_check_reads_the_logs_then_checks_the_alerts(
    fail: bool, caplog: pytest.LogCaptureFixture
) -> None:
    calls: list[str] = []
    check = main.minute_check(_Step(calls, fail), _Step(calls))  # type: ignore[arg-type]

    await check(4)

    # A log read error does not stop the alerts.
    assert calls == ["collect", "evaluate 4"]
    assert ("The log read stopped with an error" in caplog.text) is fail


@pytest.mark.anyio
async def test_the_app_context_has_the_log_reader(tmp_path: Path) -> None:
    app = create_app(make_env(tmp_path), workers=[])

    async with app.router.lifespan_context(app):
        ctx: AppContext = app.state.ctx
        assert ctx.logs.unknown_hosts() == []


@pytest.mark.anyio
async def test_a_db_connection_stays_open_while_wt_runs(tmp_path: Path) -> None:
    """Else SQLite makes its -wal file again for each use: this is slow, and it fails on
    a full disk.
    """
    app = create_app(make_env(tmp_path), workers=[])
    wal = tmp_path / "wt.db-wal"

    async with app.router.lifespan_context(app):
        assert wal.exists()
    assert not wal.exists()
