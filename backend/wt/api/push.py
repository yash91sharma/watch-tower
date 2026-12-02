"""/api/push: VAPID public key, device subscriptions, test push and script push."""

import asyncio
import hmac
import logging
from datetime import datetime
from typing import Annotated, Self

from fastapi import APIRouter, Depends, Header, HTTPException, Path
from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from wt.api.deps import Ctx
from wt.crypto import SecretKeyError
from wt.notify.messages import MAX_BODY, Message, Priority, push_test_message
from wt.notify.push import (
    MAX_SUBSCRIPTIONS,
    SubscriptionItem,
    SubscriptionLimitError,
    delete_subscription,
    get_or_create_vapid,
    has_subscriptions,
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


def _strip(value: object) -> object:
    return value.strip() if isinstance(value, str) else value


def push_path(value: str) -> str:
    """Validate a relative WT path for a notification click."""
    if (
        not value.startswith("/")
        or value.startswith("//")
        or len(value) > 200
        or any(char.isspace() or ord(char) < 32 for char in value)
    ):
        raise ValueError("Give a relative path starting with /")
    return value


DeviceLabel = Annotated[
    str, BeforeValidator(_strip), StringConstraints(min_length=1, max_length=64)
]
PushTitle = Annotated[
    str, BeforeValidator(_strip), StringConstraints(min_length=1, max_length=120)
]
PushBody = Annotated[
    str, BeforeValidator(_strip), StringConstraints(min_length=1, max_length=MAX_BODY)
]
PushPath = Annotated[str, AfterValidator(push_path)]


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


class PushSendIn(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    title: PushTitle
    body: PushBody
    priority: Priority = "default"
    path: PushPath = "/"


def _sub_out(item: SubscriptionItem) -> PushSubscriptionOut:
    return PushSubscriptionOut(
        id=item.id,
        endpoint_hash=item.endpoint_hash,
        label=item.label,
        created=item.created,
    )


def require_push_token(
    ctx: Ctx,
    authorization: Annotated[str | None, Header()] = None,
) -> None:
    expected = ctx.env.push_token
    if (
        expected is None
        or authorization is None
        or not authorization.startswith("Bearer ")
        or not hmac.compare_digest(
            authorization.removeprefix("Bearer "), expected.get_secret_value()
        )
    ):
        raise HTTPException(401, "Invalid or missing push token")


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
    if not await asyncio.to_thread(has_subscriptions, ctx.engine):
        raise HTTPException(400, "Enable notifications on a device first.")
    if not await send_all(push_test_message(), ctx.engine, ctx.env):
        raise HTTPException(502, "No device accepted the test notification.")


@public_router.post(
    "/send", status_code=204, dependencies=[Depends(require_push_token)]
)
async def send_script_push(body: PushSendIn, ctx: Ctx) -> None:
    if not await asyncio.to_thread(has_subscriptions, ctx.engine):
        raise HTTPException(409, "No device is subscribed to notifications.")
    message = Message(
        title=body.title,
        body=body.body,
        path=body.path,
        priority=body.priority,
    )
    if not await send_all(message, ctx.engine, ctx.env):
        raise HTTPException(502, "No device accepted the notification.")
