"""Web Push subscription storage, VAPID key persistence and the send to one device."""

import asyncio
import hashlib
import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal, Self

import httpx
from pydantic import SecretStr
from sqlalchemy import Engine, func
from sqlmodel import Session, col, delete, select

from wt import clock
from wt.config import Env
from wt.crypto import open_secret, seal_secret
from wt.db.models import PushSubscription, Setting
from wt.net import safe_async_client
from wt.notify.messages import Message
from wt.notify.webpush import (
    VAPID_SETTING_KEY,
    VapidKeys,
    WebPushError,
    encrypt_payload,
    endpoint_origin,
    generate_vapid_keys,
    is_allowed_push_endpoint,
    vapid_auth_header,
)

log = logging.getLogger(__name__)

MAX_SUBSCRIPTIONS = 20
MAX_CALLS = 10
TIMEOUT_SECONDS = 10
TTL_SECONDS = 86_400
# Every WT push shows a notification. "high" tells the push service (FCM on Android) to
# deliver it at once, also when the phone is in Doze. `Message.priority` is for the inbox.
URGENCY = "high"

# "stale": the device is gone. "retry": a temporary fault. "rejected": a permanent fault.
Outcome = Literal["sent", "stale", "retry", "rejected"]

_SECONDS = re.compile(r"[0-9]{1,6}")


class SubscriptionLimitError(Exception):
    """There are already MAX_SUBSCRIPTIONS subscribed devices."""


@dataclass(frozen=True)
class SubscriptionItem:
    id: int
    endpoint_hash: str
    label: str
    created: datetime


@dataclass(frozen=True)
class Target:
    """One subscribed device, with the open secrets."""

    id: int
    endpoint_hash: str
    endpoint: str
    p256dh: str
    auth: str


@dataclass(frozen=True)
class Targets:
    vapid: VapidKeys
    items: list[Target]


@dataclass(frozen=True)
class SendResult:
    outcome: Outcome
    # The wait that the push server asked for (Retry-After).
    retry_after: timedelta = timedelta()


def endpoint_hash(endpoint: str) -> str:
    return hashlib.sha256(endpoint.encode()).hexdigest()


def get_or_create_vapid(engine: Engine, secret_key: SecretStr | None) -> VapidKeys:
    """Load the VAPID keypair, or generate and save one on first use."""
    with Session(engine) as session:
        return _vapid_in_session(session, secret_key)


def list_subscriptions(engine: Engine) -> list[SubscriptionItem]:
    with Session(engine) as session:
        rows = session.exec(
            select(PushSubscription).order_by(
                col(PushSubscription.created), col(PushSubscription.id)
            )
        ).all()
        return [_to_item(row) for row in rows]


def save_subscription(
    engine: Engine,
    endpoint: str,
    p256dh: str,
    auth: str,
    label: str,
    secret_key: SecretStr | None,
) -> SubscriptionItem:
    """Create or update a subscription by `endpoint_hash`."""
    digest = endpoint_hash(endpoint)
    sealed_endpoint = seal_secret(endpoint, secret_key)
    sealed_p256dh = seal_secret(p256dh, secret_key)
    sealed_auth = seal_secret(auth, secret_key)

    with Session(engine) as session:
        row = session.exec(
            select(PushSubscription).where(
                col(PushSubscription.endpoint_hash) == digest
            )
        ).first()
        if row is None:
            count = session.exec(
                select(func.count()).select_from(PushSubscription)
            ).one()
            if count >= MAX_SUBSCRIPTIONS:
                raise SubscriptionLimitError
            row = PushSubscription(
                endpoint_hash=digest,
                endpoint=sealed_endpoint,
                p256dh=sealed_p256dh,
                auth=sealed_auth,
                label=label,
                created=clock.now(),
            )
            session.add(row)
        else:
            row.endpoint = sealed_endpoint
            row.p256dh = sealed_p256dh
            row.auth = sealed_auth
            row.label = label
        session.flush()
        item = _to_item(row)
        session.commit()
        return item


def delete_subscription(engine: Engine, subscription_id: int) -> bool:
    with Session(engine) as session:
        result = session.exec(
            delete(PushSubscription).where(col(PushSubscription.id) == subscription_id)
        )
        session.commit()
        return result.rowcount == 1


def load_targets(engine: Engine, secret_key: SecretStr | None) -> Targets | None:
    """The VAPID keys and all subscribed devices. None if no device is subscribed.

    Raises SecretKeyError if WT_SECRET_KEY does not open them.
    """
    with Session(engine) as session:
        rows = session.exec(
            select(PushSubscription).order_by(col(PushSubscription.id))
        ).all()
        if not rows:
            return None
        vapid = _vapid_in_session(session, secret_key)
        targets: list[Target] = []
        for row in rows:
            assert row.id is not None  # noqa: S101
            targets.append(
                Target(
                    id=row.id,
                    endpoint_hash=row.endpoint_hash,
                    endpoint=open_secret(row.endpoint, secret_key),
                    p256dh=open_secret(row.p256dh, secret_key),
                    auth=open_secret(row.auth, secret_key),
                )
            )
        return Targets(vapid, targets)


class PushSender:
    """Sends messages to single devices, with 1 HTTP client. Use it with `async with`."""

    def __init__(self, env: Env, vapid: VapidKeys) -> None:
        self._test_url = env.push_test_url
        self._vapid = vapid
        # The VAPID header is the same for all devices of a push server.
        self._auth_headers: dict[str, str] = {}
        self._semaphore = asyncio.Semaphore(MAX_CALLS)
        # The client does the DNS and SSRF check of the endpoint when it connects.
        self._client = (
            httpx.AsyncClient(
                timeout=TIMEOUT_SECONDS, follow_redirects=False, trust_env=False
            )
            if env.push_test_url
            else safe_async_client(TIMEOUT_SECONDS, env.docker_host)
        )

    async def __aenter__(self) -> Self:
        await self._client.__aenter__()
        return self

    async def __aexit__(self, *_args: object) -> None:
        await self._client.aclose()

    async def send(
        self, target: Target, message: Message, created: datetime
    ) -> SendResult:
        """Encrypt the message and send it to one device. `created` is the event time."""
        if not is_allowed_push_endpoint(target.endpoint, self._test_url):
            log.warning("Blocked Web Push endpoint for subscription %d", target.id)
            return SendResult("rejected")
        payload = json.dumps(
            {
                "title": message.title,
                "body": message.body,
                "path": message.path,
                # Milliseconds, for the `timestamp` of the browser notification.
                "timestamp": int(created.timestamp() * 1000),
            }
        ).encode()
        age = int((clock.now() - created).total_seconds())
        try:
            headers = {
                "Authorization": self._auth_header(target.endpoint),
                "Content-Type": "application/octet-stream",
                "Content-Encoding": "aes128gcm",
                "TTL": str(max(0, TTL_SECONDS - age)),
                "Urgency": URGENCY,
            }
            body = encrypt_payload(payload, target.p256dh, target.auth)
        except WebPushError as error:
            log.warning(
                "Cannot encrypt Web Push message for subscription %d: %s",
                target.id,
                error,
            )
            return SendResult("rejected")
        async with self._semaphore:
            try:
                response = await self._client.post(
                    target.endpoint, content=body, headers=headers
                )
            except httpx.HTTPError as error:
                log.warning(
                    "Cannot send the Web Push message: %s", type(error).__name__
                )
                return SendResult("retry")
        return _result(response)

    def _auth_header(self, endpoint: str) -> str:
        origin = endpoint_origin(endpoint)
        if origin not in self._auth_headers:
            self._auth_headers[origin] = vapid_auth_header(
                self._vapid, endpoint, int(clock.now().timestamp())
            )
        return self._auth_headers[origin]


def _result(response: httpx.Response) -> SendResult:
    status = response.status_code
    if 200 <= status < 300:
        return SendResult("sent")
    if status in (404, 410):
        return SendResult("stale")
    log.warning("Web Push relay returned HTTP %d", status)
    if status in (408, 429) or status >= 500:
        retry_after = response.headers.get("Retry-After", "")
        seconds = int(retry_after) if _SECONDS.fullmatch(retry_after) else 0
        return SendResult("retry", timedelta(seconds=seconds))
    return SendResult("rejected")


def _vapid_in_session(session: Session, secret_key: SecretStr | None) -> VapidKeys:
    row = session.get(Setting, VAPID_SETTING_KEY)
    if row is None:
        keys = generate_vapid_keys()
        session.add(
            Setting(
                key=VAPID_SETTING_KEY,
                value=keys.model_copy(
                    update={"private_key": seal_secret(keys.private_key, secret_key)}
                ).model_dump(),
            )
        )
        session.commit()
        return keys
    stored = VapidKeys.model_validate(row.value)
    return stored.model_copy(
        update={"private_key": open_secret(stored.private_key, secret_key)}
    )


def _to_item(row: PushSubscription) -> SubscriptionItem:
    assert row.id is not None  # noqa: S101
    return SubscriptionItem(
        id=row.id,
        endpoint_hash=row.endpoint_hash,
        label=row.label,
        created=row.created,
    )
