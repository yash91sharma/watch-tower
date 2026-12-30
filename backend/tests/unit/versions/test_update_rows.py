"""Tests for the update rows of the check run (respx, clock)."""

import json
import socket
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
import respx
from sqlalchemy import Engine
from sqlmodel import Session, select

from tests.factories import make_info
from wt.bus import Bus
from wt.clock import FakeClock
from wt.config import Env, Settings, save_settings
from wt.db.models import Container, Severity, SummaryStatus, Update
from wt.docker.inventory import Inventory
from wt.versions.cache import status_caches
from wt.versions.check import CheckRunner
from wt.versions.updates import current_updates

pytestmark = pytest.mark.anyio

API = "http://github.test"
HUB = "http://hub.test"
LLM = "http://llm.test"
SOURCE = "org.opencontainers.image.source"
WEB = make_info(image="nginx:1.0", docker_id="id-1", source="https://github.com/o/web")


def release(tag: str, body: str | None = None) -> dict[str, object]:
    return {
        "tag_name": tag,
        "body": f"Notes {tag}" if body is None else body,
        "draft": False,
        "prerelease": False,
    }


def llm_reply(
    severity: str = "normal",
    summary: str = "New features.",
    reason: str = "Only adds routine features.",
) -> httpx.Response:
    content = json.dumps({"summary": summary, "reason": reason, "severity": severity})
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


def mock_github(latest: str = "1.2", body: str | None = None) -> None:
    respx.get(f"{API}/repos/o/web/releases/latest").mock(
        return_value=httpx.Response(
            200, json=release(latest, body), headers={"ETag": f'"{latest}"'}
        )
    )
    respx.get(f"{API}/repos/o/web/releases").mock(
        return_value=httpx.Response(
            200,
            json=[release("1.2", body), release("1.1"), release("1.0")],
        )
    )


@pytest.fixture(autouse=True)
def resolve_llm_host(monkeypatch: pytest.MonkeyPatch) -> None:
    def resolve(
        host: str, port: object, *args: object, **kwargs: object
    ) -> list[tuple[int, int, int, str, tuple[str, int]]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("172.18.0.4", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)


@pytest.fixture
async def setup(db_engine: Engine) -> tuple[CheckRunner, Inventory]:
    save_settings(db_engine, Settings(llm_url=LLM, llm_model="m"))
    inventory = Inventory(db_engine)
    await inventory.update(WEB)
    env = Env(data_dir=Path("."), github_api_url=API, dockerhub_api_url=HUB)
    return CheckRunner(db_engine, env, inventory, Bus()), inventory


def updates(engine: Engine) -> list[Update]:
    with Session(engine) as session:
        return list(session.exec(select(Update)))


def current(engine: Engine) -> Update | None:
    with Session(engine) as session:
        container = session.exec(select(Container).where(Container.name == "web")).one()
        return current_updates(session, [container], status_caches(session)).get("web")


async def test_update_row_has_notes_severity_summary_status_and_reason(
    setup: tuple[CheckRunner, Inventory], db_engine: Engine, clock: FakeClock
) -> None:
    runner, _ = setup
    with respx.mock:
        mock_github()
        route = respx.post(f"{LLM}/v1/chat/completions").mock(return_value=llm_reply())

        await runner.run()

    [row] = updates(db_engine)
    assert (row.from_version, row.to_version) == ("1.0", "1.2")
    assert row.release_notes == "## 1.2\n\nNotes 1.2\n\n## 1.1\n\nNotes 1.1"
    assert (
        row.severity,
        row.summary,
        row.summary_status,
        row.severity_reason,
        row.notified_at,
    ) == (
        Severity.NORMAL,
        "New features.",
        SummaryStatus.OK,
        "Only adds routine features.",
        None,
    )
    user_content = json.loads(route.calls.last.request.content)["messages"][1][
        "content"
    ]
    assert user_content.startswith("Container: web\nUpdate: 1.0 -> 1.2\n\n")
    assert current(db_engine) == row


async def test_second_run_makes_no_new_row_and_no_llm_call(
    setup: tuple[CheckRunner, Inventory], db_engine: Engine, clock: FakeClock
) -> None:
    runner, _ = setup
    with respx.mock:
        mock_github()
        llm = respx.post(f"{LLM}/v1/chat/completions").mock(return_value=llm_reply())

        await runner.run()
        await runner.run()

    assert len(updates(db_engine)) == 1
    assert llm.call_count == 1


async def test_failed_summary_is_retried_on_next_check_and_keeps_notified_at(
    setup: tuple[CheckRunner, Inventory], db_engine: Engine, clock: FakeClock
) -> None:
    runner, _ = setup
    with respx.mock:
        mock_github(body="Security fix in auth.")
        llm = respx.post(f"{LLM}/v1/chat/completions").mock(
            return_value=httpx.Response(500)
        )
        await runner.run()

    [failed] = updates(db_engine)
    assert failed.summary == ""
    assert failed.summary_status is SummaryStatus.FAILED
    assert failed.severity_reason == ""
    assert failed.severity is Severity.CRITICAL
    assert llm.call_count == 2

    with Session(db_engine) as session:
        row = session.exec(select(Update)).one()
        row.notified_at = clock.now()
        session.add(row)
        session.commit()

    with respx.mock:
        mock_github(body="Security fix in auth.")
        llm2 = respx.post(f"{LLM}/v1/chat/completions").mock(
            return_value=llm_reply(
                severity="normal",
                summary="Updates security docs.",
                reason="No vulnerability fixed.",
            )
        )
        await runner.run()
        await runner.run()

    [recovered] = updates(db_engine)
    assert recovered.summary == "Updates security docs."
    assert recovered.summary_status is SummaryStatus.OK
    assert recovered.severity_reason == "No vulnerability fixed."
    assert recovered.severity is Severity.NORMAL
    assert recovered.notified_at == clock.now()
    assert llm2.call_count == 1


async def test_llm_off_saves_status_none_and_enabling_llm_summarizes_later(
    setup: tuple[CheckRunner, Inventory], db_engine: Engine, clock: FakeClock
) -> None:
    runner, _ = setup
    save_settings(db_engine, Settings())
    with respx.mock:
        mock_github()
        await runner.run()
        await runner.run()

    [row] = updates(db_engine)
    assert row.summary == ""
    assert row.summary_status is SummaryStatus.NONE

    save_settings(db_engine, Settings(llm_url=LLM, llm_model="m"))
    with respx.mock:
        mock_github()
        llm = respx.post(f"{LLM}/v1/chat/completions").mock(return_value=llm_reply())
        await runner.run()

    [row] = updates(db_engine)
    assert row.summary_status is SummaryStatus.OK
    assert row.summary == "New features."
    assert llm.call_count == 1


async def test_docker_hub_update_has_status_none_and_never_retries_llm(
    db_engine: Engine, clock: FakeClock
) -> None:
    save_settings(db_engine, Settings(llm_url=LLM, llm_model="m"))
    inventory = Inventory(db_engine)
    await inventory.update(
        make_info(
            name="search",
            image="org/app:1.0.0",
            docker_id="id-2",
            source="https://hub.docker.com/r/org/app",
        )
    )
    env = Env(data_dir=Path("."), github_api_url=API, dockerhub_api_url=HUB)
    runner = CheckRunner(db_engine, env, inventory, Bus())
    with respx.mock:
        respx.get(f"{HUB}/v2/namespaces/org/repositories/app/tags").mock(
            return_value=httpx.Response(
                200,
                json={"results": [{"name": "1.1.0"}, {"name": "1.0.0"}], "next": None},
            )
        )
        llm = respx.post(f"{LLM}/v1/chat/completions")

        await runner.run()
        await runner.run()

    [row] = updates(db_engine)
    assert row.release_notes == ""
    assert row.summary_status is SummaryStatus.NONE
    assert not llm.called


async def test_new_running_version_makes_new_notes_and_keeps_notified_at(
    setup: tuple[CheckRunner, Inventory], db_engine: Engine, clock: FakeClock
) -> None:
    runner, inventory = setup
    with respx.mock:
        mock_github()
        llm = respx.post(f"{LLM}/v1/chat/completions").mock(return_value=llm_reply())
        await runner.run()
        with Session(db_engine) as session:
            row = session.exec(select(Update)).one()
            row.notified_at = clock.now()
            session.add(row)
            session.commit()

        await inventory.update(replace(WEB, image="nginx:1.1"))
        await runner.run()

    [row] = updates(db_engine)
    assert (row.from_version, row.release_notes) == ("1.1", "## 1.2\n\nNotes 1.2")
    assert row.notified_at == clock.now()
    assert llm.call_count == 2


async def test_old_rows_are_not_current(
    setup: tuple[CheckRunner, Inventory], db_engine: Engine, clock: FakeClock
) -> None:
    runner, inventory = setup
    with respx.mock:
        mock_github("1.1")
        respx.post(f"{LLM}/v1/chat/completions").mock(return_value=llm_reply())
        await runner.run()
    with respx.mock:
        mock_github("1.2")
        respx.post(f"{LLM}/v1/chat/completions").mock(return_value=llm_reply())
        await runner.run()

    # The row of 1.1 is gone: WT keeps only the latest version.
    assert [row.to_version for row in updates(db_engine)] == ["1.2"]
    current_row = current(db_engine)
    assert current_row is not None
    assert current_row.to_version == "1.2"

    await inventory.update(replace(WEB, image="nginx:1.2"))
    with respx.mock:
        respx.get(f"{API}/repos/o/web/releases/latest").mock(
            return_value=httpx.Response(304)
        )
        await runner.run()

    assert current(db_engine) is None


async def add_apps(inventory: Inventory, count: int) -> None:
    """Watch the apps "app0", "app1" ... in place of "web". A higher number has longer
    release notes.
    """
    assert inventory.remove("web", "id-1")
    for index in range(count):
        await inventory.update(
            make_info(f"app{index}", f"o/app{index}:1.0", source=f"o/app{index}")
        )
        latest = release("1.1", "x" * (index + 1))
        respx.get(f"{API}/repos/o/app{index}/releases/latest").respond(200, json=latest)
        respx.get(f"{API}/repos/o/app{index}/releases").respond(200, json=[latest])


async def test_each_summary_is_saved_at_once(
    setup: tuple[CheckRunner, Inventory], db_engine: Engine, clock: FakeClock
) -> None:
    """A stop of WT in a long check must not lose the summaries that it has."""
    runner, inventory = setup
    saved: list[int] = []

    def answer(_request: httpx.Request) -> httpx.Response:
        saved.append(len(updates(db_engine)))
        return llm_reply()

    with respx.mock:
        await add_apps(inventory, 3)
        respx.post(f"{LLM}/v1/chat/completions").mock(side_effect=answer)
        await runner.run()

    assert saved == [0, 1, 2]


async def test_wt_does_not_ask_an_llm_with_no_answer_for_each_update(
    setup: tuple[CheckRunner, Inventory], db_engine: Engine, clock: FakeClock
) -> None:
    runner, inventory = setup
    with respx.mock:
        await add_apps(inventory, 3)
        llm = respx.post(f"{LLM}/v1/chat/completions").mock(
            side_effect=httpx.ConnectError("no server")
        )
        await runner.run()

        # The first try and its retry, only for the update with the shortest notes.
        assert llm.call_count == 2
        assert "Container: app0" in llm.calls.last.request.content.decode()
        assert [row.summary_status for row in updates(db_engine)] == [
            SummaryStatus.FAILED
        ] * 3

        llm.mock(side_effect=None, return_value=llm_reply())
        await runner.run()

    assert [row.summary_status for row in updates(db_engine)] == [SummaryStatus.OK] * 3


async def test_a_bad_answer_does_not_stop_the_other_summaries(
    setup: tuple[CheckRunner, Inventory], db_engine: Engine, clock: FakeClock
) -> None:
    runner, inventory = setup
    with respx.mock:
        await add_apps(inventory, 2)
        respx.post(f"{LLM}/v1/chat/completions").mock(
            side_effect=[httpx.Response(200, json={}), llm_reply()]
        )
        await runner.run()

    assert [row.summary_status for row in updates(db_engine)] == [
        SummaryStatus.FAILED,
        SummaryStatus.OK,
    ]
