"""Web Push subscription storage, VAPID key persistence and async delivery."""

import asyncio
import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

import httpx
from pydantic import SecretStr
from sqlalchemy import Engine, func
from sqlmodel import Session, col, delete, select

from wt import clock
from wt.config import Env
from wt.crypto import SecretKeyError, open_secret, seal_secret
from wt.db.models import NotificationKind, PushSubscription, Setting
from wt.net import safe_async_client
from wt.notify.history import record_notification
from wt.notify.messages import Message
from wt.notify.webpush import (
    VAPID_SETTING_KEY,
    VapidKeys,
    WebPushError,
    encrypt_payload,
    endpoint_origin,
    generate_vapid_keys,
    is_valid_push_endpoint,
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

_Outcome = Literal["sent", "stale", "failed"]
SendStatus = Literal["sent", "no_subscriptions", "failed"]


class SubscriptionLimitError(Exception):
    """There are already MAX_SUBSCRIPTIONS subscribed devices."""


@dataclass(frozen=True)
class SubscriptionItem:
    id: int
    endpoint_hash: str
    label: str
    created: datetime


@dataclass(frozen=True)
class _Target:
    id: int
    endpoint: str
    p256dh: str
    auth: str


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


async def send_all(message: Message, engine: Engine, env: Env) -> SendStatus:
    """Encrypt and send `message` to all subscribed devices.

    Deletes 404/410 rows. Gives "sent" if at least one device accepted the message,
    "no_subscriptions" when no device is subscribed, or "failed".
    """
    try:
        loaded = await asyncio.to_thread(_load_targets, engine, env.secret_key)
    except SecretKeyError as error:
        log.error("Cannot open Web Push secrets: %s", error)
        return "failed"
    if loaded is None:
        return "no_subscriptions"

    vapid, targets = loaded
    payload = json.dumps(
        {"title": message.title, "body": message.body, "path": message.path}
    ).encode()
    now_epoch = int(clock.now().timestamp())
    auth_cache: dict[str, str] = {}
    semaphore = asyncio.Semaphore(MAX_CALLS)

    client = (
        httpx.AsyncClient(
            timeout=TIMEOUT_SECONDS, follow_redirects=False, trust_env=False
        )
        if env.push_test_url
        else safe_async_client(TIMEOUT_SECONDS, env.docker_host)
    )

    async def send_one(target: _Target) -> _Outcome:
        if not await asyncio.to_thread(
            is_valid_push_endpoint, target.endpoint, env.docker_host, env.push_test_url
        ):
            log.warning("Blocked Web Push endpoint for subscription %d", target.id)
            return "failed"
        try:
            origin = endpoint_origin(target.endpoint)
            if origin not in auth_cache:
                auth_cache[origin] = vapid_auth_header(
                    vapid, target.endpoint, now_epoch
                )
            headers = {
                "Authorization": auth_cache[origin],
                "Content-Type": "application/octet-stream",
                "Content-Encoding": "aes128gcm",
                "TTL": str(TTL_SECONDS),
                "Urgency": URGENCY,
            }
            body = encrypt_payload(payload, target.p256dh, target.auth)
        except WebPushError as error:
            log.warning(
                "Cannot encrypt Web Push message for subscription %d: %s",
                target.id,
                error,
            )
            return "failed"
        async with semaphore:
            try:
                response = await client.post(
                    target.endpoint, content=body, headers=headers
                )
            except httpx.HTTPError as error:
                log.warning(
                    "Cannot send the Web Push message: %s", type(error).__name__
                )
                return "failed"
        if 200 <= response.status_code < 300:
            return "sent"
        if response.status_code in (404, 410):
            return "stale"
        log.warning("Web Push relay returned HTTP %d", response.status_code)
        return "failed"

    async with client:
        outcomes = await asyncio.gather(*(send_one(target) for target in targets))

    stale_ids = [
        target.id
        for target, outcome in zip(targets, outcomes, strict=True)
        if outcome == "stale"
    ]
    if stale_ids:
        await asyncio.to_thread(_delete_ids, engine, stale_ids)
    return "sent" if any(outcome == "sent" for outcome in outcomes) else "failed"


async def send_custom(message: Message, engine: Engine, env: Env) -> SendStatus:
    """Send a custom message (`wt notify`, `POST /api/push/send`) to all devices.

    Saves it in the inbox when a device got it.
    """
    status = await send_all(message, engine, env)
    if status == "sent":
        await asyncio.to_thread(
            record_notification, engine, kind=NotificationKind.CUSTOM, message=message
        )
    return status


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


def _load_targets(
    engine: Engine, secret_key: SecretStr | None
) -> tuple[VapidKeys, list[_Target]] | None:
    with Session(engine) as session:
        rows = session.exec(
            select(PushSubscription).order_by(col(PushSubscription.id))
        ).all()
        if not rows:
            return None
        vapid = _vapid_in_session(session, secret_key)
        targets: list[_Target] = []
        for row in rows:
            assert row.id is not None  # noqa: S101
            targets.append(
                _Target(
                    id=row.id,
                    endpoint=open_secret(row.endpoint, secret_key),
                    p256dh=open_secret(row.p256dh, secret_key),
                    auth=open_secret(row.auth, secret_key),
                )
            )
        return vapid, targets


def _delete_ids(engine: Engine, ids: list[int]) -> None:
    with Session(engine) as session:
        session.exec(delete(PushSubscription).where(col(PushSubscription.id).in_(ids)))
        session.commit()


def _to_item(row: PushSubscription) -> SubscriptionItem:
    assert row.id is not None  # noqa: S101
    return SubscriptionItem(
        id=row.id,
        endpoint_hash=row.endpoint_hash,
        label=row.label,
        created=row.created,
    )
