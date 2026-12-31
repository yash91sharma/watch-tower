"""Tests for wt.logs.reader with FakeDocker, a fake clock and a real DB."""

import asyncio
import json
import logging
import sqlite3
import threading
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, event
from sqlmodel import Session, col, select

from tests.factories import make_info
from tests.fake_docker import FakeDocker
from tests.wait import wait_until
from wt.clock import FakeClock
from wt.db.models import (
    Container,
    ErrorSource,
    ErrorType,
    ErrorTypeCount,
    LogSample,
    MetricTier,
)
from wt.docker.inventory import Inventory
from wt.docker.logs import LogLine
from wt.logs import reader as reader_module
from wt.logs.reader import FailedLogin, LogReader

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 1, 1, tzinfo=UTC)
APP = replace(
    make_info("app", "photos:1"),
    names=frozenset({"app", "photos"}),
    ips=frozenset({"172.18.0.5"}),
)
TRAEFIK = make_info("traefik", "traefik:v3.1.2")


def at(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


def log(seconds: float, text: str) -> LogLine:
    return LogLine(at(seconds), "stdout", text)


def access(seconds: float, host: str, status: int, **fields: object) -> LogLine:
    data: dict[str, object] = {
        "ClientHost": "192.168.1.20",
        "DownstreamStatus": status,
        "Duration": 50_000_000,
        "RequestMethod": "GET",
        "RequestPath": "/",
        "RouterName": "app@docker",
        "ServiceURL": f"http://{host}:2283",
        "level": "info",
    }
    data.update(fields)
    return log(seconds, json.dumps(data))


@pytest.fixture
async def docker(db_engine: Engine, clock: FakeClock) -> FakeDocker:
    fake = FakeDocker()
    fake.add(APP)
    fake.add(TRAEFIK)
    fake.log_lines = {"app": [], "traefik": []}
    return fake


@pytest.fixture
async def inventory(db_engine: Engine, docker: FakeDocker) -> Inventory:
    inventory = Inventory(db_engine)
    await inventory.sync_all(docker)
    return inventory


@pytest.fixture
def reader(db_engine: Engine, inventory: Inventory, docker: FakeDocker) -> LogReader:
    return LogReader(db_engine, inventory, lambda: docker)


async def collect_at(reader: LogReader, clock: FakeClock, seconds: float) -> None:
    clock.set(at(seconds))
    await reader.collect()


def samples(
    engine: Engine, tier: MetricTier = MetricTier.MINUTE
) -> dict[tuple[str, datetime], LogSample]:
    with Session(engine) as session:
        names = {row.id: row.name for row in session.exec(select(Container))}
        rows = session.exec(select(LogSample).where(col(LogSample.tier) == tier))
        return {(names[row.container_id], row.time): row for row in rows}


def error_types(engine: Engine) -> dict[str, tuple[ErrorSource, int]]:
    """Text -> (source, sum of the hour counts)."""
    with Session(engine) as session:
        result: dict[str, tuple[ErrorSource, int]] = {}
        for item in session.exec(select(ErrorType)):
            counts = session.exec(
                select(ErrorTypeCount).where(ErrorTypeCount.error_type_id == item.id)
            )
            result[item.text] = (item.source, sum(row.count for row in counts))
        return result


async def test_counts_the_lines_and_saves_the_closed_minutes(
    db_engine: Engine, docker: FakeDocker, reader: LogReader, clock: FakeClock
) -> None:
    docker.log_lines["app"] = [
        log(10, "INFO start"),
        log(20, "ERROR: db down"),
        log(70, "WARN slow"),
    ]

    await collect_at(reader, clock, 80)

    rows = samples(db_engine)
    assert (rows["app", at(0)].lines, rows["app", at(0)].errors) == (2, 1)
    # A container that WT read has a row, also with no lines.
    assert rows["traefik", at(0)].lines == 0
    # The minute 00:01 is not over: no row yet.
    assert ("app", at(60)) not in rows

    await collect_at(reader, clock, 125)

    rows = samples(db_engine)
    assert (rows["app", at(60)].lines, rows["app", at(60)].warnings) == (1, 1)
    assert rows["app", at(0)].lines == 2


async def test_a_restart_in_a_minute_keeps_the_saved_counts(
    db_engine: Engine, docker: FakeDocker, inventory: Inventory, clock: FakeClock
) -> None:
    """Two readers save the same minute, as when WT restarts in it: WT adds the counts."""
    docker.log_lines["app"] = [log(10, "ERROR: db down")]
    before = LogReader(db_engine, inventory, lambda: docker)
    clock.set(at(30))
    after = LogReader(db_engine, inventory, lambda: docker)
    await collect_at(before, clock, 65)
    docker.log_lines["app"] = [log(40, "WARN slow"), log(50, "INFO ok")]

    await collect_at(after, clock, 65)

    row = samples(db_engine)["app", at(0)]
    assert (row.lines, row.warnings, row.errors) == (3, 1, 1)


async def test_no_old_lines_at_start(
    db_engine: Engine, docker: FakeDocker, reader: LogReader, clock: FakeClock
) -> None:
    docker.log_lines["app"] = [log(-30, "ERROR: before WT"), log(10, "INFO after")]

    await collect_at(reader, clock, 65)

    row = samples(db_engine)["app", at(0)]
    assert (row.lines, row.errors) == (1, 0)


async def test_requests_from_the_traefik_access_log(
    db_engine: Engine, docker: FakeDocker, reader: LogReader, clock: FakeClock
) -> None:
    docker.log_lines["traefik"] = [
        access(5, "photos", 200),
        access(6, "172.18.0.5", 502, RequestPath="/api/assets/42?key=secret"),
        access(7, "other-app", 200),
        access(
            8,
            "app",
            401,
            ClientHost="203.0.113.7",
            RequestMethod="POST",
            RequestPath="/login",
        ),
        log(9, "time=x level=info msg=traefik own line"),
    ]

    await collect_at(reader, clock, 65)

    app = samples(db_engine)["app", at(0)]
    assert (app.requests, app.status_2xx, app.status_4xx, app.status_5xx) == (
        3,
        1,
        1,
        1,
    )
    assert (app.gateway_errors, app.failed_logins) == (1, 1)
    assert samples(db_engine)["traefik", at(0)].lines == 5
    assert reader.unknown_hosts() == ["other-app"]
    assert reader.last_access_line == at(8)
    assert reader.access_source == "traefik"
    assert reader.failed_logins("app") == [
        FailedLogin(at(8), "203.0.113.7", "POST /login")
    ]
    assert error_types(db_engine) == {
        "GET /api/assets/<*> → 502": (ErrorSource.REQUEST, 1)
    }

    # WT keeps the IP addresses of the failed logins for 15 minutes only.
    await collect_at(reader, clock, 8 + 15 * 60 + 1)
    assert reader.failed_logins("app") == []


async def test_a_large_upload_has_no_response_time(
    db_engine: Engine, docker: FakeDocker, reader: LogReader, clock: FakeClock
) -> None:
    docker.log_lines["traefik"] = [
        access(5, "app", 200, RequestMethod="POST", RequestContentSize=4_200_000),
        access(6, "app", 200, RequestMethod="POST", RequestContentSize=300),
    ]

    await collect_at(reader, clock, 65)

    app = samples(db_engine)["app", at(0)]
    assert app.requests == 2
    assert sum(app.durations) == 1


async def test_error_types_with_counts_for_each_hour(
    db_engine: Engine, docker: FakeDocker, reader: LogReader, clock: FakeClock
) -> None:
    docker.log_lines["app"] = [
        log(10, "ERROR: timeout after 30 s"),
        log(11, "ERROR: timeout after 31 s"),
        log(12, "ERROR: disk full"),
        log(13, "INFO: not an error"),
    ]
    await collect_at(reader, clock, 65)
    docker.log_lines["app"].append(log(70, "ERROR: timeout after 9 s"))

    await collect_at(reader, clock, 125)

    assert error_types(db_engine) == {
        "ERROR: timeout after <*> s": (ErrorSource.LOG, 3),
        "ERROR: disk full": (ErrorSource.LOG, 1),
    }
    with Session(db_engine) as session:
        timeout = session.exec(
            select(ErrorType).where(ErrorType.text == "ERROR: timeout after <*> s")
        ).one()
    assert (timeout.first_seen, timeout.last_seen) == (at(0), at(60))


async def test_wt_answers_while_it_parses_the_lines(
    db_engine: Engine,
    docker: FakeDocker,
    reader: LogReader,
    clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The parsing runs in a thread, so the event loop (API, health checks) continues."""
    parsing, answered = threading.Event(), threading.Event()
    in_time: list[bool] = []

    def slow_error_text(_line: str) -> str:
        parsing.set()
        in_time.append(answered.wait(timeout=5))
        return "slow"

    monkeypatch.setattr(reader_module, "error_text", slow_error_text)
    docker.log_lines["app"] = [log(10, "ERROR: db down")]

    async def answer() -> None:
        await asyncio.to_thread(parsing.wait, 5)
        answered.set()

    await asyncio.gather(collect_at(reader, clock, 65), answer())

    assert in_time == [True]
    assert error_types(db_engine) == {"slow": (ErrorSource.LOG, 1)}


async def test_an_unusual_line_does_not_stop_the_read(
    db_engine: Engine, docker: FakeDocker, reader: LogReader, clock: FakeClock
) -> None:
    """One bad line must not stop the counts of all containers."""
    deep = '{"level": "error", "data": ' + "[" * 100_000 + "]" * 100_000 + "}"
    docker.log_lines["app"] = [log(10, deep), log(11, "ERROR: db down")]
    docker.log_lines["traefik"] = [log(12, deep), access(13, "photos", 200)]

    await collect_at(reader, clock, 65)

    rows = samples(db_engine)
    assert (rows["app", at(0)].lines, rows["app", at(0)].errors) == (2, 1)
    assert rows["traefik", at(0)].lines == 2
    assert reader.last_access_line == at(13)


async def test_max_100_error_types_for_each_container(
    db_engine: Engine, docker: FakeDocker, reader: LogReader, clock: FakeClock
) -> None:
    docker.log_lines["app"] = [
        log(1 + index / 1000, f"ERROR: case {'x' * index}") for index in range(1, 103)
    ]

    await collect_at(reader, clock, 65)

    assert len(error_types(db_engine)) == 100
    assert samples(db_engine)["app", at(0)].errors == 102


async def test_a_stopped_container_gets_one_last_read(
    db_engine: Engine,
    docker: FakeDocker,
    inventory: Inventory,
    reader: LogReader,
    clock: FakeClock,
) -> None:
    await collect_at(reader, clock, 5)
    docker.log_lines["app"] = [log(30, "ERROR: crash")]
    stopped = replace(APP, state="exited")
    docker.add(stopped)
    await inventory.update(stopped)

    await collect_at(reader, clock, 65)
    docker.log_lines["app"].append(log(90, "INFO: not read"))
    await collect_at(reader, clock, 125)

    rows = samples(db_engine)
    assert rows["app", at(0)].errors == 1
    # WT does not read a stopped container again: no row (not a row with 0).
    assert ("app", at(60)) not in rows
    assert ("traefik", at(60)) in rows


async def test_a_late_line_goes_into_the_open_minute(
    db_engine: Engine, docker: FakeDocker, reader: LogReader, clock: FakeClock
) -> None:
    docker.log_lines["app"] = [log(10, "INFO one")]
    await collect_at(reader, clock, 65)
    # Docker writes a line of the minute 00:00 after WT saved that minute.
    docker.log_lines["app"].append(log(50, "INFO late"))

    await collect_at(reader, clock, 125)

    rows = samples(db_engine)
    assert rows["app", at(0)].lines == 1
    assert rows["app", at(60)].lines == 1


async def test_the_rollup_sums_the_minutes(
    db_engine: Engine, docker: FakeDocker, reader: LogReader, clock: FakeClock
) -> None:
    docker.log_lines["traefik"] = [
        access(60 * minute + 10, "app", 200) for minute in range(15)
    ]
    for minute in range(1, 16):
        await collect_at(reader, clock, 60 * minute + 5)

    quarter = samples(db_engine, MetricTier.QUARTER)["app", at(0)]
    assert quarter.requests == 15
    assert sum(quarter.durations) == 15


async def test_a_warning_when_a_container_writes_more_than_the_limit(
    docker: FakeDocker,
    reader: LogReader,
    clock: FakeClock,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(reader_module, "MAX_LINES", 3)
    docker.log_lines["app"] = [log(1 + index, "INFO x") for index in range(5)]

    with caplog.at_level(logging.WARNING):
        await collect_at(reader, clock, 65)

    assert "app wrote 3 lines or more" in caplog.text


async def test_wt_parses_the_lines_in_batches(
    db_engine: Engine,
    docker: FakeDocker,
    reader: LogReader,
    clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Many long lines must not fill the memory. When Docker stops in the middle, WT
    keeps the batches that it parsed, and counts each line one time.
    """
    monkeypatch.setattr(reader_module, "BATCH_CHARS", 20)
    docker.log_lines["app"] = [
        log(1 + index, f"ERROR: {word}")
        for index, word in enumerate(("one", "two", "three", "four", "five"))
    ]
    monkeypatch.setattr(reader_module, "FIRST_LINES", 1)
    # The first batch has 2 lines. The third line is in a batch that is not full.
    docker.log_fail_after["app"] = 3

    await collect_at(reader, clock, 65)

    row = samples(db_engine)["app", at(0)]
    assert (row.lines, row.errors) == (2, 2)

    docker.log_fail_after.clear()
    await collect_at(reader, clock, 125)

    assert error_types(db_engine) == {
        f"ERROR: {word}": (ErrorSource.LOG, 1)
        for word in ("one", "two", "three", "four", "five")
    }


async def test_wt_does_not_count_a_line_with_no_time(
    db_engine: Engine, docker: FakeDocker, reader: LogReader, clock: FakeClock
) -> None:
    docker.log_lines["app"] = [
        LogLine(None, "stdout", "ERROR: no time"),
        log(10, "INFO x"),
    ]

    await collect_at(reader, clock, 65)

    row = samples(db_engine)["app", at(0)]
    assert (row.lines, row.errors) == (1, 0)


async def test_wt_counts_only_the_newest_lines(
    db_engine: Engine,
    docker: FakeDocker,
    reader: LogReader,
    clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(reader_module, "MAX_LINES", 3)
    docker.log_lines["app"] = [
        log(1, "ERROR: old"),
        log(2, "INFO x"),
        log(3, "INFO x"),
        log(4, "INFO x"),
    ]

    await collect_at(reader, clock, 65)

    row = samples(db_engine)["app", at(0)]
    assert (row.lines, row.errors) == (3, 0)


async def test_a_read_with_few_new_lines_asks_docker_for_few_lines(
    db_engine: Engine, docker: FakeDocker, reader: LogReader, clock: FakeClock
) -> None:
    """Docker reads all lines of `tail` from the disk, also when none of them is new."""
    docker.log_lines["app"] = [log(10, "INFO one")]
    await collect_at(reader, clock, 65)
    docker.log_calls.clear()

    docker.log_lines["app"] += [log(70, "INFO two"), log(80, "ERROR: three")]
    await collect_at(reader, clock, 125)
    await collect_at(reader, clock, 185)

    assert (
        docker.log_calls
        == [
            ("app", reader_module.FIRST_LINES),
            ("traefik", reader_module.FIRST_LINES),
        ]
        * 2
    )
    rows = samples(db_engine)
    assert (rows["app", at(0)].lines, rows["app", at(60)].lines) == (1, 2)
    assert rows["app", at(60)].errors == 1


@pytest.mark.parametrize(
    "text",
    [
        "INFO x",
        # Docker counts 3 parts for this line: 2 of them are more than the first read.
        "INFO " + "x" * 40_000,
    ],
)
async def test_wt_reads_again_when_the_first_read_is_too_small(
    db_engine: Engine,
    docker: FakeDocker,
    reader: LogReader,
    clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    text: str,
) -> None:
    monkeypatch.setattr(reader_module, "FIRST_LINES", 4)
    docker.log_lines["app"] = [log(10, "INFO first")]
    await collect_at(reader, clock, 65)

    docker.log_lines["app"] += [log(70 + index, text) for index in range(6)]
    await collect_at(reader, clock, 125)

    assert docker.log_calls[-2:] == [
        ("app", reader_module.MAX_LINES),
        ("traefik", 4),
    ]
    assert samples(db_engine)["app", at(60)].lines == 6


async def test_a_docker_error_skips_the_read(
    db_engine: Engine, docker: FakeDocker, reader: LogReader, clock: FakeClock
) -> None:
    docker.fail = True

    await collect_at(reader, clock, 65)

    assert samples(db_engine) == {}


async def test_the_access_log_status(
    docker: FakeDocker, reader: LogReader, clock: FakeClock
) -> None:
    clock.set(at(0))
    assert reader.access_log_label() == "No access log found. See the README."

    docker.log_lines["traefik"] = [
        access(5, "photos", 200),
        access(6, "photos", 200),
        *(access(7, f"host-{index}", 200) for index in range(7)),
    ]
    await collect_at(reader, clock, 65)

    assert reader.access_log_label() == (
        "Access log: found in traefik. 2 requests in the last hour. Not matched to a "
        "container: host-0, host-1, host-2, host-3, host-4 and 2 more."
    )

    # No access line in the last hour.
    docker.log_lines["traefik"] = []
    await collect_at(reader, clock, 7 + 3601)
    assert reader.access_log_label() == "No access log found. See the README."


async def test_the_access_log_status_with_all_hosts_matched(
    docker: FakeDocker, reader: LogReader, clock: FakeClock
) -> None:
    docker.log_lines["traefik"] = [access(5, "photos", 200)]

    await collect_at(reader, clock, 65)

    assert reader.access_log_label() == (
        "Access log: found in traefik. 1 request in the last hour."
    )


@pytest.fixture
def disk(db_engine: Engine) -> dict[str, bool]:
    """Set "full" to True: then each write to the DB fails, as on a full disk."""
    state = {"full": False}

    def set_mode(connection: sqlite3.Connection, _record: object) -> None:
        connection.execute(f"PRAGMA query_only={'ON' if state['full'] else 'OFF'}")

    event.listen(db_engine, "connect", set_mode)
    return state


async def test_a_failed_save_is_done_again_in_the_next_minute(
    db_engine: Engine,
    docker: FakeDocker,
    reader: LogReader,
    clock: FakeClock,
    disk: dict[str, bool],
    caplog: pytest.LogCaptureFixture,
) -> None:
    docker.log_lines["app"] = [log(10, "ERROR: db down")]
    disk["full"] = True
    await collect_at(reader, clock, 65)
    assert "Cannot save the log counts" in caplog.text
    assert samples(db_engine) == {}

    docker.log_lines["app"].append(log(70, "INFO ok"))
    disk["full"] = False
    await collect_at(reader, clock, 125)

    rows = samples(db_engine)
    assert (rows["app", at(0)].lines, rows["app", at(0)].errors) == (1, 1)
    assert (rows["app", at(60)].lines, rows["app", at(60)].errors) == (1, 0)
    assert rows["traefik", at(0)].lines == 0
    assert error_types(db_engine) == {"ERROR: db down": (ErrorSource.LOG, 1)}


async def test_a_failed_save_does_not_count_the_saved_lines_two_times(
    db_engine: Engine,
    docker: FakeDocker,
    inventory: Inventory,
    clock: FakeClock,
    disk: dict[str, bool],
) -> None:
    """WT restarts in a minute that it already saved. Then the save of the rest fails."""
    docker.log_lines["app"] = [log(10, "INFO one")]
    clock.set(at(0))
    first = LogReader(db_engine, inventory, lambda: docker)
    second = LogReader(db_engine, inventory, lambda: docker)
    await collect_at(first, clock, 65)

    disk["full"] = True
    await collect_at(second, clock, 65)
    disk["full"] = False
    await collect_at(second, clock, 125)

    assert samples(db_engine)["app", at(0)].lines == 2


async def test_wt_keeps_the_minutes_of_failed_saves_for_a_limited_time(
    db_engine: Engine,
    docker: FakeDocker,
    reader: LogReader,
    clock: FakeClock,
    disk: dict[str, bool],
) -> None:
    """Else a disk that stays full fills the memory."""
    docker.log_lines["app"] = [log(10, "INFO old"), log(130, "INFO new")]
    disk["full"] = True
    await collect_at(reader, clock, 125)
    await collect_at(reader, clock, 47 * 60)

    disk["full"] = False
    await collect_at(reader, clock, 47 * 60 + 5)

    rows = samples(db_engine)
    assert min(time for _, time in rows) == at(120)
    assert rows["app", at(120)].lines == 1


async def test_a_container_that_hangs_does_not_stop_the_reads_of_the_others(
    db_engine: Engine, docker: FakeDocker, reader: LogReader, clock: FakeClock
) -> None:
    docker.log_lines["traefik"] = [log(10, "INFO x")]
    docker.log_hang["app"] = asyncio.Event()
    clock.set(at(65))
    task = asyncio.create_task(reader.collect())
    try:
        await wait_until(
            lambda: ("traefik", reader_module.FIRST_LINES) in docker.log_calls
        )
    finally:
        docker.log_hang["app"].set()
        await task

    assert samples(db_engine)["traefik", at(0)].lines == 1


async def test_wt_parses_one_container_at_a_time(
    reader: LogReader, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The access log of Traefik changes the counts of the other containers."""
    active = 0
    most = 0

    def slow_parse(*_args: object) -> None:
        nonlocal active, most
        active += 1
        most = max(most, active)
        threading.Event().wait(0.02)
        active -= 1

    monkeypatch.setattr(reader, "_parse", slow_parse)
    await collect_at(reader, clock, 65)

    assert most == 1
