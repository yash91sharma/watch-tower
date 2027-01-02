"""The push queue: 1 queue in memory for each subscribed device, with retries.

The first try of a message is immediate. After a temporary fault (for example no internet),
the message waits in the queue of that device.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from wt import clock
from wt.config import Env
from wt.crypto import SecretKeyError
from wt.notify.messages import Message
from wt.notify.push import (
    PushSender,
    Target,
    delete_subscription,
    load_targets,
)
from wt.notify.webpush import VapidKeys

log = logging.getLogger(__name__)

# The wait before each retry. After the last one, WT drops the message.
RETRY_WAITS = (timedelta(minutes=1), timedelta(minutes=15), timedelta(minutes=60))
MAX_RETRY_AFTER = timedelta(minutes=60)
# The newest messages that WT keeps for each device.
MAX_WAITING = 100
# How often the worker looks for messages to try again.
CHECK_SECONDS = 10
_NOT_BLOCKED = datetime.min.replace(tzinfo=UTC)

# "sent": at least 1 device has the message. "queued": no device has it, WT tries again.
SendStatus = Literal["sent", "queued", "no_subscriptions", "failed"]
OnSent = Callable[[], Awaitable[None]]


@dataclass(eq=False)
class _Push:
    """One message. All devices share it."""

    message: Message
    created: datetime
    waits: tuple[timedelta, ...]
    # Called 1 time, when the first device gets the message.
    on_sent: OnSent | None
    update_ids: frozenset[int]
    sent: bool = False


@dataclass(eq=False)
class _Waiting:
    """A message in the queue of one device."""

    push: _Push
    next_try: datetime
    retries: int = 0


@dataclass(eq=False)
class _Device:
    """The queue of one device, oldest message first."""

    waiting: list[_Waiting] = field(default_factory=list[_Waiting])
    # The push server asked for no calls before this time (Retry-After).
    blocked_until: datetime = _NOT_BLOCKED
    last_failed: bool = False
    # Only 1 task at a time sends to a device: this keeps the order.
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def is_due(self) -> bool:
        now = clock.now()
        return any(item.next_try <= now for item in self.waiting)

    def is_blocked(self) -> bool:
        return clock.now() < self.blocked_until

    def plan_retries(self) -> int:
        """After a temporary fault: plan the next try of the due messages. The others keep
        their time. Drop the messages with no retry left, and give their number.
        """
        now = clock.now()
        kept: list[_Waiting] = []
        for item in self.waiting:
            if item.next_try <= now:
                if item.retries == len(item.push.waits):
                    continue
                item.next_try = now + item.push.waits[item.retries]
                item.retries += 1
            item.next_try = max(item.next_try, self.blocked_until)
            kept.append(item)
        dropped = len(self.waiting) - len(kept)
        self.last_failed = self.last_failed or dropped > 0
        self.waiting = kept[-MAX_WAITING:]
        return dropped


class PushQueue:
    """Sends messages to all subscribed devices and tries again after a temporary fault."""

    def __init__(self, engine: Engine, env: Env) -> None:
        self._engine = engine
        self._env = env
        # By endpoint hash: SQLite can use the row id of a removed device again.
        self._devices: dict[str, _Device] = {}

    async def send(
        self,
        message: Message,
        *,
        retry: bool = True,
        on_sent: OnSent | None = None,
        update_ids: frozenset[int] = frozenset(),
    ) -> SendStatus:
        """Try to send the message now. If this fails, keep it for the retries.

        The older messages of a device go first. `on_sent` runs 1 time, when the first
        device gets the message (now or later). `update_ids`: the updates in the message.
        """
        try:
            loaded = await asyncio.to_thread(
                load_targets, self._engine, self._env.secret_key
            )
        except SecretKeyError as error:
            log.error("Cannot open Web Push secrets: %s", error)
            return "failed"
        if loaded is None:
            return "no_subscriptions"
        now = clock.now()
        push = _Push(message, now, RETRY_WAITS if retry else (), on_sent, update_ids)
        work: list[tuple[_Device, Target]] = []
        for target in loaded.items:
            device = self._devices.setdefault(target.endpoint_hash, _Device())
            device.waiting.append(_Waiting(push, now))
            work.append((device, target))
        await self._send_waiting(loaded.vapid, work)
        if push.sent:
            return "sent"
        if any(item.push is push for device, _ in work for item in device.waiting):
            return "queued"
        return "failed"

    async def retry_due(self) -> None:
        """Try the queues again that have a due message."""
        due = {key: device for key, device in self._devices.items() if device.is_due()}
        if not due:
            return
        loaded = await asyncio.to_thread(
            load_targets, self._engine, self._env.secret_key
        )
        targets = {item.endpoint_hash: item for item in loaded.items} if loaded else {}
        # A removed device loses its queue.
        for key in due.keys() - targets.keys():
            del self._devices[key]
        if loaded is not None:
            work = [(due[key], targets[key]) for key in due.keys() & targets.keys()]
            await self._send_waiting(loaded.vapid, work)

    async def run(self) -> None:
        """Try the due messages again. Run until WT stops it (task cancel)."""
        while True:
            await clock.sleep(CHECK_SECONDS)
            await self.retry_due()

    def delivery_status(self, endpoint_hash: str) -> str | None:
        """The text for the device list. None: there is no problem."""
        device = self._devices.get(endpoint_hash)
        if device is None:
            return None
        if device.waiting:
            return f"{len(device.waiting)} waiting"
        return "Last push failed" if device.last_failed else None

    def waiting_update_ids(self) -> set[int]:
        """The updates in the messages that no device has yet."""
        return {
            update_id
            for device in self._devices.values()
            for item in device.waiting
            if not item.push.sent
            for update_id in item.push.update_ids
        }

    async def _send_waiting(
        self, vapid: VapidKeys, work: list[tuple[_Device, Target]]
    ) -> None:
        async with PushSender(self._env, vapid) as sender:
            await asyncio.gather(
                *(self._send_to(device, target, sender) for device, target in work)
            )

    async def _send_to(
        self, device: _Device, target: Target, sender: PushSender
    ) -> None:
        """Send the full queue of one device. Stop at the first temporary fault."""
        async with device.lock:
            # A different task can send the messages while this task waits for the lock.
            if not device.is_due():
                return
            while device.waiting:
                if device.is_blocked():
                    self._plan_retries(device, target)
                    return
                push = device.waiting[0].push
                result = await sender.send(target, push.message, push.created)
                if result.outcome == "retry":
                    device.blocked_until = clock.now() + min(
                        result.retry_after, MAX_RETRY_AFTER
                    )
                    self._plan_retries(device, target)
                    return
                if result.outcome == "stale":
                    device.waiting.clear()
                    await asyncio.to_thread(
                        delete_subscription, self._engine, target.id
                    )
                    return
                del device.waiting[0]
                device.last_failed = result.outcome == "rejected"
                if result.outcome == "sent" and not push.sent:
                    push.sent = True
                    if push.on_sent is not None:
                        await _call_on_sent(push.on_sent)

    def _plan_retries(self, device: _Device, target: Target) -> None:
        dropped = device.plan_retries()
        if dropped:
            log.warning(
                "WT dropped %d Web Push message(s) for subscription %d after the last try",
                dropped,
                target.id,
            )


async def _call_on_sent(on_sent: OnSent) -> None:
    """If the callback cannot save (for example the disk is full), the pushes to the other
    devices must continue.
    """
    try:
        await on_sent()
    except SQLAlchemyError as error:
        log.error("Cannot save that a push is sent: %s", error)
