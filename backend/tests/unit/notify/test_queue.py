"""Tests for wt.notify.queue: a push queue for each device, with retries (respx, clock)."""

import asyncio
import json
import socket
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
import respx
from fakes.push.crypto import decrypt_aes128gcm, make_subscriber
from sqlalchemy import Engine
from sqlalchemy.exc import OperationalError

from tests.wait import wait_until
from wt.clock import FakeClock
from wt.config import Env
from wt.notify.messages import Message
from wt.notify.push import (
    delete_subscription,
    endpoint_hash,
    get_or_create_vapid,
    list_subscriptions,
    save_subscription,
)
from wt.notify.queue import MAX_WAITING, PushQueue

pytestmark = pytest.mark.anyio

PUSH_URL = "http://push.test:8000"
PHONE = f"{PUSH_URL}/sub/phone"
LAPTOP = f"{PUSH_URL}/sub/laptop"
ENV = Env(data_dir=Path("."), push_test_url=PUSH_URL)
MINUTE = 60
START_MS = 1_767_225_600_000  # The start time of the fake clock, 2026-01-01 00:00 UTC.

OK = httpx.Response(201)
FAULT = httpx.Response(503)

Subscribe = Callable[[str], Callable[[httpx.Request], dict[str, Any]]]


def requests(route: respx.Route) -> list[httpx.Request]:
    return [call.request for call in cast("list[respx.models.Call]", route.calls)]


def message(title: str) -> Message:
    return Message(title=title, body="Body", path="/apps")


@pytest.fixture
def subscribe(db_engine: Engine) -> Subscribe:
    """Subscribe a device. Gives a function that decrypts a push to this device."""

    def add(endpoint: str) -> Callable[[httpx.Request], dict[str, Any]]:
        private, public, auth = make_subscriber()
        save_subscription(db_engine, endpoint, public, auth, "Device", None)
        return lambda request: json.loads(
            decrypt_aes128gcm(request.content, private, auth)
        )

    return add


@pytest.fixture
def queue(db_engine: Engine, clock: FakeClock) -> PushQueue:
    return PushQueue(db_engine, ENV)


async def test_a_failed_push_is_tried_again_after_1_15_and_60_minutes(
    queue: PushQueue, clock: FakeClock, subscribe: Subscribe
) -> None:
    subscribe(PHONE)
    with respx.mock:
        route = respx.post(PHONE).mock(return_value=FAULT)

        assert await queue.send(message("a")) == "queued"
        assert route.call_count == 1

        for calls, wait in ((2, 1), (3, 15), (4, 60)):
            clock.advance(wait * MINUTE - 1)
            await queue.retry_due()
            assert route.call_count == calls - 1
            clock.advance(1)
            await queue.retry_due()
            assert route.call_count == calls

        # The third retry was the last one.
        clock.advance(24 * 60 * MINUTE)
        await queue.retry_due()
        assert route.call_count == 4


async def test_a_dropped_push_is_logged_and_shows_as_failed(
    queue: PushQueue,
    clock: FakeClock,
    subscribe: Subscribe,
    caplog: pytest.LogCaptureFixture,
) -> None:
    subscribe(PHONE)
    phone = endpoint_hash(PHONE)
    assert queue.delivery_status(phone) is None
    with respx.mock:
        route = respx.post(PHONE).mock(return_value=FAULT)
        await queue.send(message("a"))
        await queue.send(message("b"))
        assert queue.delivery_status(phone) == "2 waiting"
        for wait in (1, 15, 60):
            clock.advance(wait * MINUTE)
            await queue.retry_due()

        assert queue.delivery_status(phone) == "Last push failed"
        assert "WT dropped 2 Web Push message(s)" in caplog.text

        route.mock(return_value=OK)
        await queue.send(message("c"))
    assert queue.delivery_status(phone) is None


async def test_each_device_has_its_own_queue(
    queue: PushQueue, clock: FakeClock, subscribe: Subscribe
) -> None:
    subscribe(PHONE)
    subscribe(LAPTOP)
    with respx.mock:
        phone = respx.post(PHONE).mock(side_effect=[FAULT, OK])
        laptop = respx.post(LAPTOP).mock(return_value=OK)

        assert await queue.send(message("a")) == "sent"
        assert queue.delivery_status(endpoint_hash(PHONE)) == "1 waiting"
        assert queue.delivery_status(endpoint_hash(LAPTOP)) is None
        clock.advance(MINUTE)
        await queue.retry_due()

    assert (phone.call_count, laptop.call_count) == (2, 1)
    assert queue.delivery_status(endpoint_hash(PHONE)) is None


async def test_a_new_message_sends_the_waiting_ones_first(
    queue: PushQueue, clock: FakeClock, subscribe: Subscribe
) -> None:
    decrypt = subscribe(PHONE)
    with respx.mock:
        route = respx.post(PHONE).mock(side_effect=[FAULT, OK, OK])
        await queue.send(message("web crashed"))
        clock.advance(30)

        assert await queue.send(message("web runs again")) == "sent"

    sent = [decrypt(request) for request in requests(route)][1:]
    assert [item["title"] for item in sent] == ["web crashed", "web runs again"]
    # The push has the time of the event, and the push server keeps it 24 h from then.
    assert [item["timestamp"] for item in sent] == [START_MS, START_MS + 30_000]
    assert [request.headers["TTL"] for request in requests(route)] == [
        "86400",
        "86370",
        "86400",
    ]


async def test_a_try_for_a_new_message_uses_no_retry_of_the_others(
    queue: PushQueue, clock: FakeClock, subscribe: Subscribe
) -> None:
    decrypt = subscribe(PHONE)
    with respx.mock:
        route = respx.post(PHONE).mock(return_value=FAULT)
        await queue.send(message("old"))
        for index in range(5):
            clock.advance(10)
            await queue.send(message(f"new {index}"))
        assert queue.delivery_status(endpoint_hash(PHONE)) == "6 waiting"

        route.mock(return_value=OK)
        clock.advance(10)  # 1 min after the first try of "old".
        await queue.retry_due()

    titles = [decrypt(request)["title"] for request in requests(route)]
    assert titles[-6:] == ["old", *(f"new {index}" for index in range(5))]


async def test_messages_at_the_same_time_make_one_failed_call(
    queue: PushQueue, clock: FakeClock, subscribe: Subscribe, db_engine: Engine
) -> None:
    subscribe(PHONE)
    get_or_create_vapid(db_engine, None)
    phone = endpoint_hash(PHONE)

    async def slow_fault(_request: httpx.Request) -> httpx.Response:
        # The answer comes after the second message is in the queue.
        await wait_until(lambda: queue.delivery_status(phone) == "2 waiting")
        return FAULT

    with respx.mock:
        route = respx.post(PHONE).mock(side_effect=slow_fault)

        statuses = await asyncio.gather(
            queue.send(message("a")), queue.send(message("b"))
        )

    assert statuses == ["queued", "queued"]
    assert route.call_count == 1


@pytest.mark.parametrize("status", [408, 429, 500, 503])
async def test_a_temporary_http_error_is_queued(
    queue: PushQueue, subscribe: Subscribe, status: int
) -> None:
    subscribe(PHONE)
    with respx.mock:
        respx.post(PHONE).mock(return_value=httpx.Response(status))

        assert await queue.send(message("a")) == "queued"


@pytest.mark.parametrize("status", [302, 400, 403, 413])
async def test_a_permanent_http_error_is_not_tried_again(
    queue: PushQueue, clock: FakeClock, subscribe: Subscribe, status: int
) -> None:
    subscribe(PHONE)
    with respx.mock:
        route = respx.post(PHONE).mock(return_value=httpx.Response(status))

        assert await queue.send(message("a")) == "failed"
        clock.advance(24 * 60 * MINUTE)
        await queue.retry_due()

    assert route.call_count == 1
    assert queue.delivery_status(endpoint_hash(PHONE)) == "Last push failed"


async def test_a_dns_error_is_temporary(
    db_engine: Engine,
    clock: FakeClock,
    subscribe: Subscribe,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The internet is down: the DNS gives no IP for the push server."""

    def no_dns(*_args: object, **_kwargs: object) -> list[object]:
        raise socket.gaierror

    monkeypatch.setattr(socket, "getaddrinfo", no_dns)
    subscribe("https://fcm.googleapis.com/fcm/send/1")
    queue = PushQueue(db_engine, Env(data_dir=Path(".")))

    assert await queue.send(message("a")) == "queued"


async def test_retry_after_moves_all_tries(
    queue: PushQueue, clock: FakeClock, subscribe: Subscribe
) -> None:
    subscribe(PHONE)
    with respx.mock:
        route = respx.post(PHONE).mock(
            return_value=httpx.Response(429, headers={"Retry-After": "300"})
        )
        await queue.send(message("a"))

        # No call before the time that the push server gave, also for a new message.
        clock.advance(2 * MINUTE)
        await queue.retry_due()
        assert await queue.send(message("b")) == "queued"
        assert route.call_count == 1

        route.mock(return_value=OK)
        clock.advance(3 * MINUTE)
        await queue.retry_due()
        assert route.call_count == 3


async def test_a_very_long_retry_after_is_60_minutes(
    queue: PushQueue, clock: FakeClock, subscribe: Subscribe
) -> None:
    subscribe(PHONE)
    with respx.mock:
        route = respx.post(PHONE).mock(
            side_effect=[httpx.Response(503, headers={"Retry-After": "999999"}), OK]
        )
        await queue.send(message("a"))
        clock.advance(60 * MINUTE)
        await queue.retry_due()

    assert route.call_count == 2


async def test_an_expired_device_is_deleted_with_its_queue(
    queue: PushQueue, clock: FakeClock, subscribe: Subscribe, db_engine: Engine
) -> None:
    subscribe(PHONE)
    with respx.mock:
        route = respx.post(PHONE).mock(side_effect=[FAULT, httpx.Response(410)])
        await queue.send(message("a"))

        assert await queue.send(message("b")) == "failed"
        assert list_subscriptions(db_engine) == []
        clock.advance(60 * MINUTE)
        await queue.retry_due()

    assert route.call_count == 2


@pytest.mark.parametrize("other_device", [True, False])
async def test_a_removed_device_gets_no_retry(
    queue: PushQueue,
    clock: FakeClock,
    subscribe: Subscribe,
    db_engine: Engine,
    other_device: bool,
) -> None:
    subscribe(PHONE)
    with respx.mock:
        route = respx.post(PHONE).mock(return_value=FAULT)
        await queue.send(message("a"))
        delete_subscription(db_engine, list_subscriptions(db_engine)[0].id)
        if other_device:
            subscribe(LAPTOP)
        clock.advance(MINUTE)
        await queue.retry_due()

    assert route.call_count == 1
    assert queue.delivery_status(endpoint_hash(PHONE)) is None


async def test_the_queue_keeps_the_newest_messages(
    queue: PushQueue, clock: FakeClock, subscribe: Subscribe
) -> None:
    decrypt = subscribe(PHONE)
    with respx.mock:
        route = respx.post(PHONE).mock(return_value=FAULT)
        for index in range(MAX_WAITING + 1):
            await queue.send(message(str(index)))
        assert queue.delivery_status(endpoint_hash(PHONE)) == f"{MAX_WAITING} waiting"

        route.mock(return_value=OK)
        await queue.send(message("last"))

    sent = requests(route)[-(MAX_WAITING + 1) :]
    titles = [decrypt(request)["title"] for request in sent]
    assert titles == [*(str(index) for index in range(1, MAX_WAITING + 1)), "last"]


async def test_no_retry_makes_one_try(
    queue: PushQueue, clock: FakeClock, subscribe: Subscribe
) -> None:
    subscribe(PHONE)
    with respx.mock:
        route = respx.post(PHONE).mock(return_value=FAULT)

        assert await queue.send(message("test"), retry=False) == "failed"
        clock.advance(MINUTE)
        await queue.retry_due()

    assert route.call_count == 1


async def test_on_sent_runs_one_time_when_the_first_device_gets_the_push(
    queue: PushQueue, clock: FakeClock, subscribe: Subscribe
) -> None:
    subscribe(PHONE)
    subscribe(LAPTOP)
    calls: list[int] = []

    async def on_sent() -> None:
        calls.append(1)

    with respx.mock:
        respx.post(PHONE).mock(side_effect=[FAULT, OK])
        respx.post(LAPTOP).mock(side_effect=[FAULT, OK])
        await queue.send(message("a"), on_sent=on_sent)
        assert calls == []
        clock.advance(MINUTE)
        await queue.retry_due()

    assert calls == [1]


async def test_a_failed_on_sent_does_not_stop_the_other_devices(
    queue: PushQueue,
    clock: FakeClock,
    subscribe: Subscribe,
    caplog: pytest.LogCaptureFixture,
) -> None:
    subscribe(PHONE)
    subscribe(LAPTOP)
    failed = asyncio.Event()

    async def on_sent() -> None:
        failed.set()
        raise OperationalError("UPDATE", {}, Exception("database or disk is full"))

    async def slow_answer(_request: httpx.Request) -> httpx.Response:
        # The laptop still waits for its answer when the callback of the phone fails.
        await failed.wait()
        return OK

    with respx.mock:
        phone = respx.post(PHONE).mock(return_value=OK)
        laptop = respx.post(LAPTOP).mock(side_effect=slow_answer)

        assert await queue.send(message("a"), on_sent=on_sent) == "sent"
        clock.advance(MINUTE)
        await queue.retry_due()

    assert (phone.call_count, laptop.call_count) == (1, 1)
    assert "disk is full" in caplog.text


async def test_run_tries_the_due_messages_again(
    queue: PushQueue, clock: FakeClock, subscribe: Subscribe
) -> None:
    subscribe(PHONE)
    with respx.mock:
        route = respx.post(PHONE).mock(side_effect=[FAULT, OK])
        await queue.send(message("a"))
        task = asyncio.create_task(queue.run())
        await wait_until(lambda: route.call_count == 2)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    assert route.call_count == 2
