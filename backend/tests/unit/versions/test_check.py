"""Tests for the check run in wt.versions.check (respx, clock)."""

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from sqlalchemy import Engine
from sqlmodel import Session, select

from tests.factories import make_info
from tests.wait import wait_until
from wt import clock as wt_clock
from wt.bus import Bus
from wt.clock import Clock, FakeClock
from wt.config import Env
from wt.db import LOCAL_HOST_ID
from wt.db.models import Container, RepoCache, Setting, Update
from wt.docker.inventory import Inventory
from wt.versions.check import CheckRunner, load_check_status

pytestmark = pytest.mark.anyio

API = "http://github.test"
HUB = "http://hub.test"


def latest(tag: str) -> httpx.Response:
    return httpx.Response(
        200, json={"tag_name": tag, "body": f"Notes {tag}"}, headers={"ETag": '"e"'}
    )


async def add(
    inventory: Inventory, name: str, image: str, source: str | None, **labels: str
) -> None:
    await inventory.update(make_info(name, image, labels=labels, source=source))


@pytest.fixture
async def runner(db_engine: Engine) -> CheckRunner:
    inventory = Inventory(db_engine)
    await add(inventory, "web1", "nginx:1.26", "nginx/nginx")
    await add(inventory, "web2", "nginx:1.27", "nginx/nginx")
    await add(inventory, "db", "postgres:16", "docker-library/postgres")
    await add(inventory, "nosrc", "registry.test/app:1.0", None)
    await add(inventory, "rolling", "app:latest", "o/app")
    await add(inventory, "hidden", "app:1.0", "o/hidden", **{"wt.enable": "false"})
    env = Env(data_dir=Path("."), github_api_url=API)
    return CheckRunner(db_engine, env, inventory, Bus())


async def test_one_call_per_repo_and_saved_counts(
    runner: CheckRunner, db_engine: Engine, clock: FakeClock
) -> None:
    with respx.mock:
        nginx = respx.get(f"{API}/repos/nginx/nginx/releases/latest").mock(
            return_value=latest("1.27")
        )
        respx.get(f"{API}/repos/nginx/nginx/releases").mock(
            return_value=httpx.Response(200, json=[])
        )
        postgres = respx.get(
            f"{API}/repos/docker-library/postgres/releases/latest"
        ).mock(return_value=httpx.Response(500))

        assert await runner.run() is True

    assert nginx.call_count == 1
    assert postgres.call_count == 1
    status = load_check_status(db_engine)
    assert status.last_run == clock.now()
    assert status.counts == {
        "update": 1,
        "up to date": 1,
        "error": 1,
        "no source": 1,
        "no check": 1,
    }


async def test_a_second_run_during_a_run_does_not_start(
    runner: CheckRunner, db_engine: Engine, clock: FakeClock
) -> None:
    gate = asyncio.Event()

    async def slow(request: httpx.Request) -> httpx.Response:
        await gate.wait()
        return httpx.Response(404)

    with respx.mock:
        respx.get(url__regex=rf"{API}/repos/.*/releases/latest").mock(side_effect=slow)
        first = asyncio.create_task(runner.run())
        await wait_until(lambda: runner.running)

        assert await runner.run() is False

        gate.set()
        assert await first is True
    assert runner.running is False


def saved_repos(engine: Engine) -> set[str]:
    with Session(engine) as session:
        return set(session.exec(select(RepoCache.repo)).all())


async def test_repos_that_wait_do_not_hold_back_the_other_results(
    db_engine: Engine, clock: FakeClock
) -> None:
    """For example a GitHub server that is very slow."""
    inventory = Inventory(db_engine)
    await add(inventory, "fast", "nginx:1.26", "nginx/nginx")
    for index in range(4):
        await add(inventory, f"slow{index}", "app:1.0", f"slow/app{index}")
    await add(inventory, "hub", "postgres:16.4", "dockerhub:library/postgres")
    env = Env(data_dir=Path("."), github_api_url=API, dockerhub_api_url=HUB)
    runner = CheckRunner(db_engine, env, inventory, Bus())
    gate = asyncio.Event()

    async def wait(request: httpx.Request) -> httpx.Response:
        await gate.wait()
        return httpx.Response(404)

    with respx.mock:
        respx.get(f"{API}/repos/nginx/nginx/releases/latest").respond(404)
        respx.get(url__regex=rf"{API}/repos/slow/.*").mock(side_effect=wait)
        respx.get(url__startswith=HUB).respond(json={"results": [{"name": "17.1"}]})
        run = asyncio.create_task(runner.run())

        try:
            await wait_until(lambda: len(saved_repos(db_engine)) == 2)
            assert runner.running
            assert saved_repos(db_engine) == {
                "nginx/nginx",
                "dockerhub:library/postgres@2",
            }
        finally:
            gate.set()
            await run

    assert len(saved_repos(db_engine)) == 6


async def test_no_run_yet_gives_an_empty_status(db_engine: Engine) -> None:
    status = load_check_status(db_engine)

    assert (status.last_run, status.counts) == (None, {})


async def test_status_survives_a_new_runner(
    runner: CheckRunner, db_engine: Engine, clock: FakeClock
) -> None:
    with respx.mock:
        respx.get(url__regex=rf"{API}/repos/.*/releases/latest").mock(
            return_value=httpx.Response(404)
        )
        await runner.run()

    with Session(db_engine) as session:
        row = session.get(Setting, "check_status")
    assert row is not None
    value: dict[str, Any] = row.value
    assert value["last_run"] == clock.now().isoformat()


async def test_a_gone_container_is_not_checked(
    db_engine: Engine, clock: FakeClock
) -> None:
    with Session(db_engine) as session:
        session.add(
            Container(
                host_id=LOCAL_HOST_ID, name="gone", tag="1.0", release_source="o/gone"
            )
        )
        session.commit()
    env = Env(data_dir=Path("."), github_api_url=API)
    runner = CheckRunner(db_engine, env, Inventory(db_engine), Bus())

    with respx.mock:
        route = respx.get(f"{API}/repos/o/gone/releases/latest")
        await runner.run()

    assert not route.called


async def test_after_run_is_called_after_each_run(
    db_engine: Engine, clock: FakeClock
) -> None:
    calls: list[str] = []

    async def after_run() -> None:
        calls.append("after")

    env = Env(data_dir=Path("."), github_api_url=API)
    runner = CheckRunner(
        db_engine, env, Inventory(db_engine), Bus(), after_run=after_run
    )

    await runner.run()
    await runner.run()

    assert calls == ["after", "after"]


async def test_a_run_for_some_names_checks_only_those(
    runner: CheckRunner, db_engine: Engine, clock: FakeClock
) -> None:
    with respx.mock:
        nginx = respx.get(f"{API}/repos/nginx/nginx/releases/latest").mock(
            return_value=latest("1.27")
        )
        respx.get(f"{API}/repos/nginx/nginx/releases").mock(
            return_value=httpx.Response(200, json=[])
        )
        postgres = respx.get(f"{API}/repos/docker-library/postgres/releases/latest")

        assert await runner.run(["web1", "gone"]) is True

    assert nginx.call_count == 1
    assert not postgres.called
    status = load_check_status(db_engine)
    # A partial run keeps the time of the last full run. The counts are for all containers.
    assert status.last_run is None
    assert status.counts == {
        "update": 1,
        "up to date": 1,
        "not checked": 1,
        "no source": 1,
        "no check": 1,
    }


async def test_a_partial_run_keeps_the_last_full_run_time(
    runner: CheckRunner, db_engine: Engine, clock: FakeClock
) -> None:
    with respx.mock:
        respx.get(url__regex=rf"{API}/repos/.*/releases/latest").mock(
            return_value=httpx.Response(404)
        )
        await runner.run()
        first = clock.now()
        clock.advance(60)
        await runner.run(["db"])

    assert load_check_status(db_engine).last_run == first


async def test_docker_hub_sources_get_one_call_per_tag_kind(
    db_engine: Engine, clock: FakeClock
) -> None:
    inventory = Inventory(db_engine)
    source = "dockerhub:library/postgres"
    await add(inventory, "pg1", "postgres:16.4-alpine", source)
    await add(inventory, "pg2", "postgres:16.5-alpine", source)
    await add(inventory, "pg3", "postgres:16.4", source)
    image = "searxng/searxng:2026.11.20-a7959eeaf"
    await add(inventory, "search", image, "https://hub.docker.com/r/searxng/searxng")
    env = Env(data_dir=Path("."), github_api_url=API, dockerhub_api_url=HUB)
    runner = CheckRunner(db_engine, env, inventory, Bus())
    page = {"results": [{"name": t} for t in ("17.1", "16.5-alpine", "16.4-alpine")]}
    with respx.mock:
        postgres = respx.get(
            f"{HUB}/v2/namespaces/library/repositories/postgres/tags"
        ).mock(return_value=httpx.Response(200, json=page))
        searxng = respx.get(
            f"{HUB}/v2/namespaces/searxng/repositories/searxng/tags"
        ).mock(
            return_value=httpx.Response(
                200, json={"results": [{"name": "2026.11.26-b5605b8f2"}]}
            )
        )

        await runner.run()

    # Two tag kinds of postgres (alpine and plain): two calls.
    assert postgres.call_count == 2
    assert searxng.call_count == 1
    # pg1: update to 16.5-alpine. pg2: up to date. pg3: update to 17.1. search: update.
    assert load_check_status(db_engine).counts == {"update": 3, "up to date": 1}
    with Session(db_engine) as session:
        search = session.exec(select(Container).where(Container.name == "search")).one()
        update = session.exec(
            select(Update).where(Update.container_id == search.id)
        ).one()
    assert (update.to_version, update.release_notes, update.summary) == (
        "2026.11.26-b5605b8f2",
        "",
        "",
    )


async def test_a_failed_check_now_run_is_logged(
    db_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    async def after_run() -> None:
        raise RuntimeError("after run failed")

    env = Env(data_dir=Path("."), github_api_url=API)
    runner = CheckRunner(
        db_engine, env, Inventory(db_engine), Bus(), after_run=after_run
    )

    runner.start()

    await wait_until(lambda: "The version check stopped with an error" in caplog.text)
    assert "after run failed" in caplog.text


# A rate limit: WT finishes the run with no wait, and checks the limited repos later.


def limited(seconds: int = 600) -> httpx.Response:
    return httpx.Response(429, headers={"Retry-After": str(seconds)})


def mock_latest(repo: str, *responses: httpx.Response) -> respx.Route:
    """The answers of the calls for the latest release. The last one stays."""
    respx.get(f"{API}/repos/{repo}/releases").respond(json=[])
    answers = [*responses[:-1], *[responses[-1]] * 10]
    return respx.get(f"{API}/repos/{repo}/releases/latest").mock(side_effect=answers)


async def limit_runner(
    engine: Engine, after_run: Callable[[], Awaitable[None]] | None = None
) -> CheckRunner:
    inventory = Inventory(engine)
    await add(inventory, "app", "app:1.0", "o/app")
    await add(inventory, "web", "nginx:1.26", "nginx/nginx")
    env = Env(data_dir=Path("."), github_api_url=API)
    return CheckRunner(engine, env, inventory, Bus(), after_run=after_run)


def cache_error(engine: Engine, repo: str) -> str | None:
    with Session(engine) as session:
        row = session.get(RepoCache, repo)
        return row.error if row else None


class GateClock(FakeClock):
    """A clock with sleeps that wait for `gate`."""

    def __init__(self) -> None:
        super().__init__(Clock().now())
        self.gate = asyncio.Event()
        self.sleeps: list[float] = []

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        await self.gate.wait()
        await asyncio.sleep(0)  # noqa: TID251  (let other tasks run)
        self.advance(seconds)


@pytest.fixture
def gate_clock() -> Iterator[GateClock]:
    gate = GateClock()
    wt_clock.use(gate)
    yield gate
    wt_clock.use(Clock())


async def test_a_rate_limit_does_not_hold_back_the_updates(
    db_engine: Engine, clock: FakeClock
) -> None:
    start = clock.now()
    # The update rows and the time at each after_run (WT sends the update push there).
    seen: list[tuple[int, timedelta]] = []

    async def after_run() -> None:
        with Session(db_engine) as session:
            count = len(session.exec(select(Update)).all())
        seen.append((count, clock.now() - start))

    runner = await limit_runner(db_engine, after_run)
    with respx.mock:
        app = mock_latest("o/app", limited(), latest("1.1"))
        web = mock_latest("nginx/nginx", latest("1.27"))

        assert await runner.run() is True
        await wait_until(lambda: len(seen) == 2)

    assert seen == [(1, timedelta(0)), (2, timedelta(seconds=601))]
    # The second run checks only the limited repo.
    assert (app.call_count, web.call_count) == (2, 1)
    assert load_check_status(db_engine).last_run == start


async def test_a_limit_that_is_over_waits_one_second(
    db_engine: Engine, clock: FakeClock
) -> None:
    start = clock.now()
    runner = await limit_runner(db_engine)
    with respx.mock:
        mock_latest("o/app", limited(0), latest("1.1"))
        mock_latest("nginx/nginx", latest("1.27"))

        await runner.run()
        await wait_until(lambda: "o/app" in saved_repos(db_engine))

    assert clock.now() - start == timedelta(seconds=1)


async def test_wt_stops_after_3_waits(db_engine: Engine, clock: FakeClock) -> None:
    runner = await limit_runner(db_engine)
    with respx.mock:
        app = mock_latest("o/app", limited())
        mock_latest("nginx/nginx", latest("1.27"))

        await runner.run()
        await wait_until(lambda: cache_error(db_engine, "o/app") is not None)

    assert app.call_count == 4
    assert cache_error(db_engine, "o/app") == (
        "GitHub rate limit: WT stopped after 3 waits"
    )


async def test_check_now_works_while_wt_waits_for_a_limit(
    db_engine: Engine, gate_clock: GateClock
) -> None:
    runner = await limit_runner(db_engine)
    with respx.mock:
        app = mock_latest("o/app", limited(), limited(), latest("1.1"))
        web = mock_latest("nginx/nginx", latest("1.27"))
        await runner.run()
        assert not runner.running

        # A full run has all repos: its wait replaces the old one.
        assert await runner.run() is True
        # A run for one app does not stop the wait for the other app.
        assert await runner.run(["web"]) is True

        gate_clock.gate.set()
        await wait_until(lambda: "o/app" in saved_repos(db_engine))
        await wait_until(lambda: not runner.running)
        await asyncio.sleep(0.05)  # noqa: TID251  (a second wait would run now)

    assert app.call_count == 3
    assert web.call_count == 3
    await runner.stop()


async def test_a_limited_run_for_one_app_keeps_the_other_waiting_apps(
    db_engine: Engine, gate_clock: GateClock
) -> None:
    runner = await limit_runner(db_engine)
    with respx.mock:
        app = mock_latest("o/app", limited(), latest("1.1"))
        web = mock_latest("nginx/nginx", limited(), limited(), latest("1.27"))
        await runner.run()
        await runner.run(["web"])

        gate_clock.gate.set()
        await wait_until(lambda: len(saved_repos(db_engine)) == 2)

    assert (app.call_count, web.call_count) == (2, 3)
    await runner.stop()


async def test_the_second_try_waits_for_an_active_run(
    db_engine: Engine, gate_clock: GateClock
) -> None:
    runner = await limit_runner(db_engine)
    answer = asyncio.Event()

    async def slow(_: httpx.Request) -> httpx.Response:
        await answer.wait()
        return httpx.Response(404)

    with respx.mock:
        mock_latest("o/app", limited(), latest("1.1"))
        web = respx.get(f"{API}/repos/nginx/nginx/releases/latest").respond(404)
        await runner.run()
        web.mock(side_effect=slow)
        active = asyncio.create_task(runner.run(["web"]))
        await wait_until(lambda: runner.running)

        gate_clock.gate.set()
        await wait_until(lambda: 5 in gate_clock.sleeps)
        assert "o/app" not in saved_repos(db_engine)
        answer.set()
        await active
        await wait_until(lambda: "o/app" in saved_repos(db_engine))

    await runner.stop()


async def test_stop_ends_the_wait_for_a_limit(
    db_engine: Engine, gate_clock: GateClock
) -> None:
    tasks = asyncio.all_tasks()
    runner = await limit_runner(db_engine)
    with respx.mock:
        mock_latest("o/app", limited())
        mock_latest("nginx/nginx", latest("1.27"))
        await runner.run()

    await runner.stop()

    assert asyncio.all_tasks() == tasks
