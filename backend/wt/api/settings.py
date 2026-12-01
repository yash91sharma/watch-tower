"""/api/settings: the UI settings, the secret state and the ntfy test message."""

import asyncio
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from wt.api.deps import Ctx
from wt.bus import Topic
from wt.config import (
    METRICS_INTERVALS,
    UI_SECRET_FIELDS,
    Env,
    Settings,
    load_settings,
    save_settings,
)
from wt.net import same_origin
from wt.notify.messages import ntfy_test_message
from wt.notify.ntfy import send

router = APIRouter(prefix="/settings", tags=["settings"])

SecretValue = Literal["set", "not set"]


class SecretState(BaseModel):
    """Env vars set the secrets. The UI shows only if each one is set."""

    github_token: SecretValue
    ntfy_token: SecretValue
    llm_api_key: SecretValue


class SettingsOut(BaseModel):
    values: Settings
    secrets: SecretState
    # The values that the admin can select for `metrics_interval_seconds`.
    metrics_intervals: list[int]


def settings_out(env: Env, values: Settings) -> SettingsOut:
    secrets = {
        name: "not set" if getattr(env, name) is None else "set"
        for name in UI_SECRET_FIELDS
    }
    return SettingsOut(
        values=values,
        secrets=SecretState.model_validate(secrets),
        metrics_intervals=list(METRICS_INTERVALS),
    )


@router.get("")
def get_settings(ctx: Ctx) -> SettingsOut:
    return settings_out(ctx.env, load_settings(ctx.engine))


@router.put("")
def put_settings(values: Settings, ctx: Ctx) -> SettingsOut:
    """Save all settings. Workers reload them on the `settings` bus topic."""
    save_settings(ctx.engine, values)
    ctx.bus.publish(Topic.SETTINGS)
    return settings_out(ctx.env, values)


@router.post("/ntfy-test", status_code=204)
async def ntfy_test(values: Settings, ctx: Ctx) -> None:
    """Send a test message with the form values (saved or not) and the ntfy token.

    If an ntfy URL is saved and the form targets a different origin, do not send the
    env token to the unsaved origin.
    """
    if not values.ntfy_url or not values.ntfy_topic:
        raise HTTPException(400, "Set the ntfy URL and the ntfy topic.")
    saved = await asyncio.to_thread(load_settings, ctx.engine)
    token = (
        ctx.env.ntfy_token
        if saved.ntfy_url is None or same_origin(values.ntfy_url, saved.ntfy_url)
        else None
    )
    message = ntfy_test_message(values.public_url)
    if not await send(message, values, token, ctx.env.docker_host):
        raise HTTPException(
            502,
            "ntfy did not accept the message. Check the URL, the topic and the token.",
        )
