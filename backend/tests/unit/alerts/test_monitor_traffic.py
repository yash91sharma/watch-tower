"""Tests for the traffic and log alerts in wt.alerts.monitor, and 1 push for all alerts
of a minute.
"""

import json
import socket
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pytest
import respx
from fakes.push.crypto import make_subscriber
from sqlalchemy import Engine
from sqlmodel import Session, col, select

from tests.factories import make_info
from tests.fake_docker import FakeDocker
from tests.unit.alerts.test_monitor import add_container_samples, add_vm_samples
from wt.alerts.monitor import AlertMonitor
from wt.alerts.store import active_alerts
from wt.bus import Bus
from wt.clock import FakeClock
from wt.config import Env, Settings
from wt.db import find_container
from wt.db.models import (
    AlertKind,
    ErrorSource,
    ErrorType,
    ErrorTypeCount,
    Event,
    EventKind,
    LogSample,
    MetricTier,
    Notification,
    Severity,
)
from wt.docker.inventory import Inventory
from wt.logs.reader import FailedLogin
from wt.notify.push import save_subscription
from wt.notify.queue import PushQueue

pytestmark = pytest.mark.anyio

PUSH_URL = "http://push.test:8000"
ENDPOINT = f"{PUSH_URL}/sub/1"
ENV = Env(data_dir=Path("."), push_test_url=PUSH_URL)
TRAFFIC_ONLY = Settings(alert_preset="off", traffic_alert_preset="medium")


def add_minutes(
    engine: Engine,
    clock: FakeClock,
    name: str,
    count: int,
    *,
    slow: bool = False,
    **values: int,
) -> None:
    """`count` minute rows before the current minute, each with `values`. The requests
    take up to 100 ms, or more than 5 s when `slow`.
    """
    end = clock.now().replace(second=0, microsecond=0)
    _add_rows(
        engine,
        name,
        MetricTier.MINUTE,
        [end - timedelta(minutes=count - index) for index in range(count)],
        values,
        slow=slow,
    )


def add_quarters(
    engine: Engine, clock: FakeClock, name: str, hours: int, **values: int
) -> None:
    """15-minute rows for `hours` hours before the last 10 minutes (for the normal)."""
    end = clock.now().replace(second=0, microsecond=0) - timedelta(minutes=25)
    times = [end - timedelta(minutes=15 * index) for index in range(hours * 4)]
    _add_rows(engine, name, MetricTier.QUARTER, times, values)


def _add_rows(
    engine: Engine,
    name: str,
    tier: MetricTier,
    times: list[datetime],
    values: dict[str, int],
    *,
    slow: bool = False,
) -> None:
    requests = values.get("requests", 0)
    durations = [0] * 6 + [requests] if slow else [requests] + [0] * 6
    with Session(engine) as session:
        row = find_container(session, name)
        assert row is not None
        assert row.id is not None
        for time in times:
            session.merge(
                LogSample(
                    container_id=row.id,
                    tier=tier,
                    time=time,
                    durations=durations,
                    **values,
                )
            )
        session.commit()


@pytest.fixture
async def inventory(db_engine: Engine, clock: FakeClock) -> Inventory:
    docker = FakeDocker()
    docker.add(make_info("photos", "photos:1", project="photos"))
    docker.add(make_info("wiki", "wiki:1"))
    inventory = Inventory(db_engine)
    await inventory.sync_all(docker)
    return inventory


def monitor_for(
    engine: Engine,
    inventory: Inventory,
    settings: Settings = TRAFFIC_ONLY,
    failed_logins: dict[str, list[FailedLogin]] | None = None,
) -> AlertMonitor:
    if failed_logins is None:
        return AlertMonitor(
            engine, ENV, PushQueue(engine, ENV), inventory, Bus(), FakeDocker, settings
        )
    return AlertMonitor(
        engine,
        ENV,
        PushQueue(engine, ENV),
        inventory,
        Bus(),
        FakeDocker,
        settings,
        failed_logins=lambda name: failed_logins.get(name, []),
    )


def notifications(engine: Engine) -> list[Notification]:
    with Session(engine) as session:
        return list(session.exec(select(Notification)))


async def evaluate(monitor: AlertMonitor, cores: int = 4) -> respx.Route:
    with respx.mock:
        route = respx.post(ENDPOINT).mock(return_value=httpx.Response(201))
        await monitor.evaluate(cores)
    return route


async def test_server_errors_open_close_and_cool_down(
    db_engine: Engine, clock: FakeClock, inventory: Inventory
) -> None:
    _, pub, auth = make_subscriber()
    save_subscription(db_engine, ENDPOINT, pub, auth, "Pixel", None)
    monitor = monitor_for(db_engine, inventory)
    # 120 requests and 40 server errors in 10 minutes.
    add_minutes(db_engine, clock, "photos", 10, requests=12, status_2xx=8, status_5xx=4)

    route = await evaluate(monitor)

    assert route.call_count == 1
    with Session(db_engine) as session:
        [alert] = active_alerts(session)
    assert alert.alert_key == "container:errors:photos"
    assert (alert.kind, alert.severity) == (AlertKind.CONTAINER_ERRORS, Severity.NORMAL)
    assert (alert.container_name, alert.app_label) == ("photos", "photos")
    assert alert.title == "photos: requests fail"
    assert alert.message == "33% of 120 requests failed (5xx) in 10 min."
    assert alert.notified_at is not None
    [note] = notifications(db_engine)
    assert (note.title, note.path) == ("photos: requests fail", "/containers/photos")

    # Still high: no second alert and no push.
    assert (await evaluate(monitor)).call_count == 0

    # 3 good minutes (also the 10-minute windows that end 1 and 2 minutes ago): close.
    clock.advance(12 * 60)
    add_minutes(db_engine, clock, "photos", 12, requests=12, status_2xx=12)
    await evaluate(monitor)
    with Session(db_engine) as session:
        assert active_alerts(session) == []

    # Bad again in the 15 minutes after the close: no new alert.
    clock.advance(5 * 60)
    add_minutes(db_engine, clock, "photos", 10, requests=12, status_5xx=6)
    await evaluate(monitor)
    with Session(db_engine) as session:
        assert active_alerts(session) == []
    assert len(notifications(db_engine)) == 1


async def test_slow_responses_need_3_slow_minutes_of_the_last_10(
    db_engine: Engine, clock: FakeClock, inventory: Inventory
) -> None:
    monitor = monitor_for(db_engine, inventory)
    # Slow requests 11 and 12 minutes ago, and in the last 2 minutes.
    add_minutes(db_engine, clock, "photos", 12, requests=20, slow=True)
    add_minutes(db_engine, clock, "photos", 10, requests=1)
    add_minutes(db_engine, clock, "photos", 2, requests=20, slow=True)
    await evaluate(monitor)
    with Session(db_engine) as session:
        assert active_alerts(session) == []

    add_minutes(db_engine, clock, "photos", 3, requests=20, slow=True)
    await evaluate(monitor)

    with Session(db_engine) as session:
        [alert] = active_alerts(session)
    assert alert.alert_key == "container:slow:photos"


async def test_all_alerts_of_a_minute_go_into_1_push(
    db_engine: Engine, clock: FakeClock, inventory: Inventory
) -> None:
    monitor = monitor_for(
        db_engine,
        inventory,
        Settings(alert_preset="medium", traffic_alert_preset="medium"),
    )
    # A VM CPU alert and 2 traffic alerts.
    add_vm_samples(db_engine, clock, 5, cpu=90.0)
    add_container_samples(db_engine, clock, "photos", 10, cpu=80.0)
    add_minutes(db_engine, clock, "photos", 10, requests=12, status_5xx=12)
    add_minutes(db_engine, clock, "wiki", 10, errors=5)

    await evaluate(monitor, cores=4)

    with Session(db_engine) as session:
        keys = {alert.alert_key for alert in active_alerts(session)}
    assert keys == {
        "vm:cpu",
        "container:errors:photos",
        "container:log_errors:wiki",
    }
    [note] = notifications(db_engine)
    assert note.title == "3 alerts"
    assert note.path == "/"
    # Half or more of the requests fail: critical.
    assert note.priority == "high"
    # Critical first.
    assert note.body.splitlines() == [
        "VM CPU high",
        "photos: requests fail",
        "wiki: many error lines",
    ]


async def test_the_resource_check_does_not_close_the_traffic_alerts(
    db_engine: Engine, clock: FakeClock, inventory: Inventory
) -> None:
    monitor = monitor_for(
        db_engine,
        inventory,
        Settings(alert_preset="medium", traffic_alert_preset="medium"),
    )
    add_minutes(db_engine, clock, "wiki", 10, errors=5)
    await evaluate(monitor)
    add_vm_samples(db_engine, clock, 5)

    await evaluate(monitor)

    with Session(db_engine) as session:
        assert [alert.alert_key for alert in active_alerts(session)] == [
            "container:log_errors:wiki"
        ]


async def test_off_closes_only_the_alerts_of_its_setting(
    db_engine: Engine, clock: FakeClock, inventory: Inventory
) -> None:
    monitor = monitor_for(
        db_engine,
        inventory,
        Settings(alert_preset="medium", traffic_alert_preset="medium"),
    )
    add_vm_samples(db_engine, clock, 5, cpu=90.0)
    add_minutes(db_engine, clock, "wiki", 10, errors=5)
    await evaluate(monitor)

    await monitor.apply_settings(
        Settings(alert_preset="off", traffic_alert_preset="medium")
    )
    with Session(db_engine) as session:
        assert [a.alert_key for a in active_alerts(session)] == [
            "container:log_errors:wiki"
        ]

    await monitor.apply_settings(
        Settings(alert_preset="off", traffic_alert_preset="off")
    )
    with Session(db_engine) as session:
        assert active_alerts(session) == []
    # Off: no traffic alerts.
    clock.advance(30 * 60)
    add_minutes(db_engine, clock, "wiki", 10, errors=50)
    await evaluate(monitor)
    with Session(db_engine) as session:
        assert active_alerts(session) == []


async def test_the_texts_use_the_normal_the_top_error_and_the_failed_logins(
    db_engine: Engine, clock: FakeClock, inventory: Inventory
) -> None:
    logins = {
        "photos": [
            FailedLogin(clock.now(), "203.0.113.7", "POST /login"),
            FailedLogin(clock.now(), "203.0.113.7", "POST /login"),
            FailedLogin(clock.now(), "10.0.0.2", "GET /api"),
        ]
    }
    monitor = monitor_for(db_engine, inventory, failed_logins=logins)
    # 6 hours of normal: 1 error line in 15 minutes.
    add_quarters(db_engine, clock, "wiki", 6, errors=1)
    add_minutes(db_engine, clock, "wiki", 10, errors=3)
    add_minutes(db_engine, clock, "photos", 10, requests=6, failed_logins=6)
    with Session(db_engine) as session:
        wiki = find_container(session, "wiki")
        assert wiki is not None
        assert wiki.id is not None
        hour = clock.now().replace(minute=0, second=0, microsecond=0)
        for text, first_seen, count in [
            ("timeout after <*> s", hour - timedelta(days=2), 3),
            ("disk full", clock.now() - timedelta(minutes=5), 20),
            # The same count: the first text wins.
            ("zzz", clock.now() - timedelta(minutes=5), 20),
        ]:
            item = ErrorType(
                container_id=wiki.id,
                source=ErrorSource.LOG,
                key=text,
                text=text,
                first_seen=first_seen,
                last_seen=clock.now() - timedelta(minutes=1),
            )
            session.add(item)
            session.flush()
            assert item.id is not None
            session.add(ErrorTypeCount(error_type_id=item.id, time=hour, count=count))
        session.commit()

    await evaluate(monitor)

    with Session(db_engine) as session:
        alerts = {alert.alert_key: alert for alert in active_alerts(session)}
    assert alerts["container:log_errors:wiki"].message == (
        '30 error lines in 10 min. Normal: 1. Top: "disk full".'
    )
    assert alerts["container:auth:photos"].message == (
        "60 responses with 401/403 in 10 min, most from 203.0.113.7 (POST /login)."
    )


async def test_a_new_error_type_needs_24_hours_of_data(
    db_engine: Engine, clock: FakeClock, inventory: Inventory
) -> None:
    monitor = monitor_for(db_engine, inventory)
    add_quarters(db_engine, clock, "wiki", 25, errors=1)
    add_minutes(db_engine, clock, "wiki", 10, errors=3)
    with Session(db_engine) as session:
        wiki = find_container(session, "wiki")
        assert wiki is not None
        assert wiki.id is not None
        item = ErrorType(
            container_id=wiki.id,
            source=ErrorSource.LOG,
            key="k",
            text="disk full",
            first_seen=clock.now() - timedelta(hours=1),
            last_seen=clock.now(),
        )
        session.add(item)
        session.flush()
        assert item.id is not None
        hour = clock.now().replace(minute=0, second=0, microsecond=0)
        session.add(ErrorTypeCount(error_type_id=item.id, time=hour, count=30))
        session.commit()

    await evaluate(monitor)

    with Session(db_engine) as session:
        [alert] = active_alerts(session)
    assert alert.message.endswith('Top: "disk full" (new).')


async def test_the_settings_of_an_app_turn_an_alert_off(
    db_engine: Engine, clock: FakeClock, inventory: Inventory
) -> None:
    with Session(db_engine) as session:
        wiki = find_container(session, "wiki")
        assert wiki is not None
        wiki.alert_log_errors = False
        session.add(wiki)
        session.commit()
    add_minutes(db_engine, clock, "wiki", 10, errors=50)

    await evaluate(monitor_for(db_engine, inventory))

    with Session(db_engine) as session:
        assert active_alerts(session) == []


async def test_an_app_with_no_counts_closes_its_alerts(
    db_engine: Engine, clock: FakeClock, inventory: Inventory
) -> None:
    monitor = monitor_for(db_engine, inventory)
    add_minutes(db_engine, clock, "wiki", 10, errors=50)
    await evaluate(monitor)

    # WT did not read wiki in the last 12 minutes (it stopped).
    clock.advance(20 * 60)
    await evaluate(monitor)

    with Session(db_engine) as session:
        assert active_alerts(session) == []


async def test_1_llm_call_gives_the_push_summary_and_the_line_of_each_alert(
    db_engine: Engine,
    clock: FakeClock,
    inventory: Inventory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def resolve(
        host: str, port: object, *args: object, **kwargs: object
    ) -> list[tuple[int, int, int, str, tuple[str, int]]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("172.18.0.4", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    settings = Settings(
        alert_preset="off",
        traffic_alert_preset="medium",
        llm_url="http://llm.example.com:11434",
        llm_model="qwen3:4b",
    )
    monitor = monitor_for(db_engine, inventory, settings)
    add_minutes(db_engine, clock, "photos", 10, requests=12, status_5xx=6)
    # 25 hours of data: WT can tell a new error type.
    add_quarters(db_engine, clock, "wiki", 25, errors=1)
    add_minutes(db_engine, clock, "wiki", 10, errors=5)
    old = clock.now() - timedelta(days=2)
    with Session(db_engine) as session:
        wiki = find_container(session, "wiki")
        assert wiki is not None
        assert wiki.id is not None
        hour = clock.now().replace(minute=0, second=0, microsecond=0)
        for text, first_seen, count in [
            ("timeout after <*> s", old, 1),
            ("disk full", clock.now() - timedelta(minutes=5), 20),
            ("db locked", old, 9),
            # The same count as number 3: the first text wins, and number 4 is not in
            # the prompt.
            ("zzz", old, 1),
        ]:
            item = ErrorType(
                container_id=wiki.id,
                source=ErrorSource.LOG,
                key=text,
                text=text,
                first_seen=first_seen,
                last_seen=clock.now() - timedelta(minutes=1),
            )
            session.add(item)
            session.flush()
            assert item.id is not None
            session.add(ErrorTypeCount(error_type_id=item.id, time=hour, count=count))
        session.commit()
    content = {
        "summary": "The database stopped: photos and wiki fail.",
        "lines": ["photos fails: no database.", "wiki writes db errors."],
    }
    reply = httpx.Response(
        200, json={"choices": [{"message": {"content": json.dumps(content)}}]}
    )

    with respx.mock:
        route = respx.post("http://llm.example.com:11434/v1/chat/completions").mock(
            return_value=reply
        )
        await monitor.evaluate(4)

    assert route.call_count == 1
    prompt = json.loads(route.calls.last.request.content)["messages"][1]["content"]
    assert (
        'Top error types: "disk full" (20 lines, new); "db locked" (9 lines); '
        '"timeout after <*> s" (1 line)'
    ) in prompt
    with Session(db_engine) as session:
        alerts = {alert.alert_key: alert for alert in active_alerts(session)}
    assert alerts["container:errors:photos"].message == "photos fails: no database."
    assert alerts["container:errors:photos"].llm_used is True
    assert alerts["container:log_errors:wiki"].message == "wiki writes db errors."
    [note] = notifications(db_engine)
    assert (note.title, note.body) == (
        "2 alerts",
        "The database stopped: photos and wiki fail.",
    )


async def test_the_update_check_saves_the_result_60_minutes_after_the_update(
    db_engine: Engine, clock: FakeClock, inventory: Inventory
) -> None:
    monitor = monitor_for(
        db_engine, inventory, Settings(alert_preset="off", traffic_alert_preset="off")
    )
    # 2 hours of rows: the update was 61 minutes ago. After it, 10% of requests fail.
    add_minutes(db_engine, clock, "photos", 120, requests=10, status_2xx=10)
    add_minutes(db_engine, clock, "photos", 61, requests=10, status_5xx=1)
    with Session(db_engine) as session:
        photos = find_container(session, "photos")
        wiki = find_container(session, "wiki")
        assert photos is not None
        assert photos.id is not None
        assert wiki is not None
        assert wiki.id is not None
        photos_id, wiki_id = photos.id, wiki.id
        start = clock.now().replace(second=0, microsecond=0)
        session.add(
            Event(
                container_id=photos.id,
                kind=EventKind.VERSION_CHANGED,
                time=start - timedelta(minutes=61),
                detail="1.8.2 → 1.9.0",
            )
        )
        # Too new: WT checks it later. And no rows: no result.
        for minutes in (30, 70):
            session.add(
                Event(
                    container_id=wiki.id,
                    kind=EventKind.VERSION_CHANGED,
                    time=start - timedelta(minutes=minutes),
                )
            )
        session.commit()

    await evaluate(monitor)

    with Session(db_engine) as session:
        results = [
            (event.container_id, event.impact_label, event.impact_worse)
            for event in session.exec(select(Event).order_by(col(Event.id)))
        ]
    assert results == [
        (photos_id, "Errors 0.0% → 10.0%", True),
        (wiki_id, None, None),
        (wiki_id, None, None),
    ]
