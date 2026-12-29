"""/api/push: VAPID public key, device subscriptions, test push and script push."""

import hmac
import logging
from datetime import datetime
from typing import Annotated, Self

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from wt.api.deps import Ctx, LabelStr, ResourceId, bearer_token
from wt.api.errors import stop_if_limited
from wt.crypto import SecretKeyError
from wt.notify.dispatch import notify_custom
from wt.notify.messages import PushSendIn, push_test_message
from wt.notify.push import (
    MAX_SUBSCRIPTIONS,
    SubscriptionLimitError,
    delete_subscription,
    get_or_create_vapid,
    list_subscriptions,
    save_subscription,
)
from wt.notify.webpush import (
    MAX_ENDPOINT_LENGTH,
    WebPushError,
    is_valid_push_endpoint,
    validate_subscription_keys,
)

log = logging.getLogger(__name__)

# Nobody can guess a push token with this many characters or more.
STRONG_TOKEN_CHARS = 32

router = APIRouter(prefix="/push", tags=["push"])
public_router = APIRouter(prefix="/push", tags=["push"])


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
    label: LabelStr


class PushSubscriptionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    endpoint_hash: str
    label: str
    created: datetime
    # The text for the device list, for example "2 waiting". Null: there is no problem.
    delivery_status: str | None = None


class PushStateOut(BaseModel):
    vapid_public_key: str
    subscriptions: list[PushSubscriptionOut]


async def _require_push_token(
    ctx: Ctx,
    authorization: Annotated[str | None, Header()] = None,
) -> None:
    expected = ctx.env.push_token.get_secret_value() if ctx.env.push_token else ""
    token = bearer_token(authorization) or ""
    correct = bool(expected) and hmac.compare_digest(token.encode(), expected.encode())
    # Wrong tokens must not block a strong token. A short token stays blocked, because
    # the limit stops the guesses.
    if not correct or len(expected) < STRONG_TOKEN_CHARS:
        stop_if_limited(ctx.push_limit.retry_after())
    if not correct:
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
    subscriptions = [
        PushSubscriptionOut(
            id=item.id,
            endpoint_hash=item.endpoint_hash,
            label=item.label,
            created=item.created,
            delivery_status=ctx.push_queue.delivery_status(item.endpoint_hash),
        )
        for item in list_subscriptions(ctx.engine)
    ]
    return PushStateOut(vapid_public_key=vapid.public_key, subscriptions=subscriptions)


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
    return PushSubscriptionOut.model_validate(item)


@router.delete("/subscriptions/{subscription_id}", status_code=204)
def remove_subscription(subscription_id: ResourceId, ctx: Ctx) -> None:
    if not delete_subscription(ctx.engine, subscription_id):
        raise HTTPException(404, "Subscription not found")


@router.post("/test", status_code=204)
async def send_test_push(ctx: Ctx) -> None:
    status = await ctx.push_queue.send(push_test_message(), retry=False)
    if status == "no_subscriptions":
        raise HTTPException(400, "Enable notifications on a device first.")
    if status == "failed":
        raise HTTPException(502, "No device accepted the test notification.")


@public_router.post(
    "/send",
    status_code=204,
    dependencies=[Depends(_require_push_token)],
    responses={202: {"description": "No device has it yet. WT tries again."}},
)
async def send_script_push(body: PushSendIn, ctx: Ctx) -> Response:
    status = await notify_custom(body.to_message(), ctx.push_queue, ctx.engine, ctx.bus)
    if status == "no_subscriptions":
        raise HTTPException(409, "No device is subscribed to notifications.")
    if status == "failed":
        raise HTTPException(502, "No device accepted the notification.")
    return Response(status_code=202 if status == "queued" else 204)
