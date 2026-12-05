"""/api/push: VAPID public key, device subscriptions, test push and script push."""

import asyncio
import hmac
import logging
from datetime import datetime
from typing import Annotated, Self

from fastapi import APIRouter, Depends, Header, HTTPException, Path
from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from wt.api.deps import Ctx
from wt.bus import Topic
from wt.crypto import SecretKeyError
from wt.db.models import NotificationKind
from wt.notify.history import record_notification
from wt.notify.messages import PushSendIn, push_test_message, strip_text
from wt.notify.push import (
    MAX_SUBSCRIPTIONS,
    SubscriptionItem,
    SubscriptionLimitError,
    delete_subscription,
    get_or_create_vapid,
    list_subscriptions,
    save_subscription,
    send_all,
)
from wt.notify.webpush import (
    MAX_ENDPOINT_LENGTH,
    WebPushError,
    is_valid_push_endpoint,
    validate_subscription_keys,
)

log = logging.getLogger(__name__)

router = APIRouter(prefix="/push", tags=["push"])
public_router = APIRouter(prefix="/push", tags=["push"])

DeviceLabel = Annotated[
    str, BeforeValidator(strip_text), StringConstraints(min_length=1, max_length=64)
]


class SubscriptionKeysIn(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    p256dh: str = Field(max_length=256)
    auth: str = Field(max_length=128)

    @model_validator(mode="after")
    def _check_keys(self) -> Self:
        try:
            validate_subscription_keys(self.p256dh, self.auth)
        except WebPushError as error:
            raise ValueError(str(error)) from None
        return self


class SubscriptionIn(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    endpoint: str = Field(min_length=1, max_length=MAX_ENDPOINT_LENGTH)
    keys: SubscriptionKeysIn
    label: DeviceLabel


class PushSubscriptionOut(BaseModel):
    id: int
    endpoint_hash: str
    label: str
    created: datetime


class PushStateOut(BaseModel):
    vapid_public_key: str
    subscriptions: list[PushSubscriptionOut]


def _sub_out(item: SubscriptionItem) -> PushSubscriptionOut:
    return PushSubscriptionOut(
        id=item.id,
        endpoint_hash=item.endpoint_hash,
        label=item.label,
        created=item.created,
    )


def _require_push_token(
    ctx: Ctx,
    authorization: Annotated[str | None, Header()] = None,
) -> None:
    retry_after = ctx.push_limit.retry_after()
    if retry_after is not None:
        raise HTTPException(
            429,
            "Too many failed attempts. Try again later.",
            headers={"Retry-After": str(retry_after)},
        )
    expected = ctx.env.push_token
    if (
        expected is None
        or authorization is None
        or not authorization.startswith("Bearer ")
        or not hmac.compare_digest(
            authorization.removeprefix("Bearer ").encode(),
            expected.get_secret_value().encode(),
        )
    ):
        ctx.push_limit.failure()
        raise HTTPException(401, "Invalid or missing push token")
    ctx.push_limit.success()


@router.get("")
def get_push_state(ctx: Ctx) -> PushStateOut:
    try:
        vapid = get_or_create_vapid(ctx.engine, ctx.env.secret_key)
    except SecretKeyError as error:
        log.error("Cannot open the VAPID key: %s", error)
        raise HTTPException(
            500, "Cannot read the VAPID key. Check WT_SECRET_KEY."
        ) from None
    items = list_subscriptions(ctx.engine)
    return PushStateOut(
        vapid_public_key=vapid.public_key,
        subscriptions=[_sub_out(item) for item in items],
    )


@router.post("/subscriptions", status_code=201)
def add_subscription(body: SubscriptionIn, ctx: Ctx) -> PushSubscriptionOut:
    if not is_valid_push_endpoint(
        body.endpoint, ctx.env.docker_host, ctx.env.push_test_url
    ):
        raise HTTPException(400, "Give a valid Web Push endpoint URL.")
    try:
        item = save_subscription(
            ctx.engine,
            body.endpoint,
            body.keys.p256dh,
            body.keys.auth,
            body.label,
            ctx.env.secret_key,
        )
    except SubscriptionLimitError:
        raise HTTPException(
            409, f"At most {MAX_SUBSCRIPTIONS} devices can subscribe."
        ) from None
    return _sub_out(item)


SubscriptionId = Annotated[int, Path(ge=1, le=1_000_000_000)]


@router.delete("/subscriptions/{subscription_id}", status_code=204)
def remove_subscription(subscription_id: SubscriptionId, ctx: Ctx) -> None:
    if not delete_subscription(ctx.engine, subscription_id):
        raise HTTPException(404, "Subscription not found")


@router.post("/test", status_code=204)
async def send_test_push(ctx: Ctx) -> None:
    status = await send_all(push_test_message(), ctx.engine, ctx.env)
    if status == "no_subscriptions":
        raise HTTPException(400, "Enable notifications on a device first.")
    if status == "failed":
        raise HTTPException(502, "No device accepted the test notification.")


@public_router.post(
    "/send", status_code=204, dependencies=[Depends(_require_push_token)]
)
async def send_script_push(body: PushSendIn, ctx: Ctx) -> None:
    message = body.to_message()
    status = await send_all(message, ctx.engine, ctx.env)
    if status == "no_subscriptions":
        raise HTTPException(409, "No device is subscribed to notifications.")
    if status == "failed":
        raise HTTPException(502, "No device accepted the notification.")
    await asyncio.to_thread(
        record_notification, ctx.engine, kind=NotificationKind.CUSTOM, message=message
    )
    ctx.bus.publish(Topic.NOTIFICATION)
