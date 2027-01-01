"""Tests for wt.notify.health_text: the LLM text of a health message."""

import json
import socket
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
import respx
from sqlalchemy import Engine
from sqlmodel import Session, select

from tests.factories import make_info
from tests.fake_docker import FakeDocker
from wt.clock import FakeClock
from wt.config import Env, Settings, save_settings
from wt.db import find_container
from wt.db.models import (
    ContainerSample,
    Event,
    EventKind,
    LogSample,
    MetricTier,
    Notification,
)
from wt.docker.inventory import Inventory
from wt.docker.logs import LogLine
from wt.notify.dispatch import notify_health
from wt.notify.health_text import health_facts
from wt.notify.messages import DOCKER_CONNECTION
from wt.notify.queue import PushQueue

pytestmark = pytest.mark.anyio

ENV = Env(data_dir=Path("."))
LLM_URL = "http://llm.example.com:11434"
GIB = 1024**3


@pytest.fixture
async def docker(db_engine: Engine, clock: FakeClock) -> FakeDocker:
    fake = FakeDocker()
    fake.add(make_info("photos"))
    fake.log_lines["photos"] = [
        LogLine(clock.now() - timedelta(minutes=1), "stderr", "ERROR: out of memory")
    ]
    await Inventory(db_engine).sync_all(fake)
    return fake


def add_facts(engine: Engine, clock: FakeClock) -> None:
    """Counts, memory, a version change and a crash of photos."""
    now = clock.now().replace(second=0, microsecond=0)
    with Session(engine) as session:
        row = find_container(session, "photos")
        assert row is not None
        assert row.id is not None
        for minute in range(1, 11):
            session.add(
                LogSample(
                    container_id=row.id,
                    tier=MetricTier.MINUTE,
                    time=now - timedelta(minutes=minute),
                    requests=12,
                    status_5xx=3,
                    errors=1,
                )
            )
        session.add(
            ContainerSample(
                container_id=row.id,
                tier=MetricTier.MINUTE,
                time=now - timedelta(minutes=1),
                cpu_percent=None,
                mem_used=int(1.9 * GIB),
                mem_limit=2 * GIB,
                net_rx_bps=None,
                net_tx_bps=None,
                disk_read_bps=None,
                disk_write_bps=None,
            )
        )
        session.add(
            Event(
                container_id=row.id,
                kind=EventKind.VERSION_CHANGED,
                time=clock.now() - timedelta(minutes=5),
                detail="1.8.2 → 1.9.0",
            )
        )
        session.add(
            Event(
                container_id=row.id,
                kind=EventKind.CRASHED,
                time=clock.now() - timedelta(minutes=12),
            )
        )
        session.commit()


async def test_health_facts_of_a_crash(
    db_engine: Engine, clock: FakeClock, docker: FakeDocker
) -> None:
    add_facts(db_engine, clock)

    facts = await health_facts(
        db_engine, "photos", EventKind.CRASHED, "Exit code 137.", lambda: docker
    )

    assert facts.title == "photos crashed"
    assert facts.detail == "Exit code 137."
    assert facts.logs == ["ERROR: out of memory"]
    assert facts.counts == (
        "Last 10 min: 120 requests, 30 server errors (5xx), 10 error lines."
    )
    assert facts.memory == "Memory: 1.9 GiB of 2.0 GiB."
    assert facts.version == "New version 1.8.2 → 1.9.0, 5 min ago."
    assert facts.duration is None


async def test_health_facts_of_an_ok_again_message_have_the_duration(
    db_engine: Engine, clock: FakeClock, docker: FakeDocker
) -> None:
    add_facts(db_engine, clock)

    facts = await health_facts(
        db_engine, "photos", EventKind.CRASH_RECOVERED, None, lambda: docker
    )

    assert facts.title == "photos runs again"
    assert facts.duration == "The problem lasted 12 min."


async def test_health_facts_with_no_data(db_engine: Engine, clock: FakeClock) -> None:
    clock.advance(2 * 3600)

    facts = await health_facts(db_engine, "gone", EventKind.UP, None, FakeDocker)

    assert (facts.logs, facts.counts, facts.memory, facts.version, facts.duration) == (
        [],
        None,
        None,
        None,
        None,
    )


async def test_notify_health_sends_the_llm_text(
    db_engine: Engine,
    clock: FakeClock,
    docker: FakeDocker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def resolve(
        host: str, port: object, *args: object, **kwargs: object
    ) -> list[tuple[int, int, int, str, tuple[str, int]]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("172.18.0.4", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    save_settings(db_engine, Settings(llm_url=LLM_URL, llm_model="qwen3:4b"))
    add_facts(db_engine, clock)
    text = "photos crashed: out of memory (exit 137), 5 min after the update to 1.9.0."
    reply = httpx.Response(
        200,
        json={
            "choices": [
                {"message": {"content": json.dumps({"cause": "oom", "message": text})}}
            ]
        },
    )

    with respx.mock:
        route = respx.post(f"{LLM_URL}/v1/chat/completions").mock(return_value=reply)
        await notify_health(
            "photos",
            EventKind.CRASHED,
            PushQueue(db_engine, ENV),
            db_engine,
            ENV,
            detail="Exit code 137.",
            docker_factory=lambda: docker,
        )

    sent = json.loads(route.calls.last.request.content)["messages"][1]["content"]
    assert "ERROR: out of memory" in sent
    assert "New version 1.8.2 → 1.9.0" in sent
    with Session(db_engine) as session:
        note = session.exec(select(Notification)).one()
    assert (note.title, note.body) == ("photos crashed", text)


async def test_notify_health_uses_the_fixed_text_when_the_llm_fails(
    db_engine: Engine,
    clock: FakeClock,
    docker: FakeDocker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def resolve(
        host: str, port: object, *args: object, **kwargs: object
    ) -> list[tuple[int, int, int, str, tuple[str, int]]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("172.18.0.4", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    save_settings(db_engine, Settings(llm_url=LLM_URL, llm_model="qwen3:4b"))

    with respx.mock:
        respx.post(f"{LLM_URL}/v1/chat/completions").mock(
            return_value=httpx.Response(500)
        )
        await notify_health(
            "photos",
            EventKind.DOWN,
            PushQueue(db_engine, ENV),
            db_engine,
            ENV,
            detail="HTTP 502",
            docker_factory=lambda: docker,
        )

    with Session(db_engine) as session:
        note = session.exec(select(Notification)).one()
    assert (note.title, note.body) == ("photos is down", "HTTP 502")


async def test_notify_health_with_no_llm_uses_the_fixed_text(
    db_engine: Engine, docker: FakeDocker
) -> None:
    await notify_health(
        "photos",
        EventKind.UP,
        PushQueue(db_engine, ENV),
        db_engine,
        ENV,
        docker_factory=lambda: docker,
    )

    with Session(db_engine) as session:
        note = session.exec(select(Notification)).one()
    assert (note.title, note.body) == ("photos is up again", "photos is up again")


async def test_the_facts_of_two_containers_have_the_logs_of_both(
    db_engine: Engine, clock: FakeClock, docker: FakeDocker
) -> None:
    docker.add(make_info("db"))
    docker.log_lines["db"] = [LogLine(clock.now(), "stderr", "disk full")]

    facts = await health_facts(
        db_engine, "db, photos", EventKind.NOT_STARTED, "Detail.", lambda: docker
    )

    assert facts.title == "2 containers did not start: db, photos"
    assert facts.logs == ["db: disk full", "photos: ERROR: out of memory"]
    assert facts.memory is None


async def test_the_facts_of_the_docker_connection_have_no_logs(
    db_engine: Engine, clock: FakeClock, docker: FakeDocker
) -> None:
    def no_client() -> FakeDocker:
        raise AssertionError("It is no container, so it has no logs")

    facts = await health_facts(
        db_engine, DOCKER_CONNECTION, EventKind.DOWN, "Detail.", no_client
    )

    assert (facts.title, facts.detail) == ("The Docker connection is down", "Detail.")
    assert facts.logs == []
