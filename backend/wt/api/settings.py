"""/api/settings: the UI settings and the secret state."""

import asyncio
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict

from wt.alerts.presets import ALERT_PRESETS, AlertPresetOut
from wt.alerts.traffic import TRAFFIC_PRESETS
from wt.api.deps import Ctx
from wt.api.errors import validation_error
from wt.bus import Topic
from wt.config import (
    METRICS_INTERVALS,
    UPTIME_INTERVALS,
    EmptyIsNone,
    Env,
    HttpUrl,
    ModelName,
    Settings,
    load_settings,
    minutes_label,
    save_settings,
)
from wt.context import AppContext
from wt.llm.client import LlmConnectionError, check_connection, https_error
from wt.net import is_safe_outbound_url

router = APIRouter(prefix="/settings", tags=["settings"])

SecretValue = Literal["set", "not set"]


class SecretState(BaseModel):
    """Env vars set the secrets. The UI shows only if each one is set."""

    github_token: SecretValue
    push_token: SecretValue
    llm_api_key: SecretValue
    secret_key: SecretValue


class UptimeIntervalOut(BaseModel):
    minutes: int
    label: str


class SettingsOut(BaseModel):
    values: Settings
    secrets: SecretState
    # The values that the admin can select for `metrics_interval_seconds`.
    metrics_intervals: list[int]
    # The presets that the admin can select for `alert_preset`.
    alert_presets: list[AlertPresetOut]
    # The presets that the admin can select for `traffic_alert_preset`.
    traffic_presets: list[AlertPresetOut]
    # The status of the Traefik access log, for example "Access log: found in traefik.
    # 1,204 requests in the last hour."
    access_log: str
    # The values that the admin can select for `uptime_interval_minutes`, with labels.
    uptime_intervals: list[UptimeIntervalOut]


def _secret_state(value: object) -> SecretValue:
    return "not set" if value is None else "set"


def settings_out(ctx: AppContext, values: Settings) -> SettingsOut:
    env = ctx.env
    return SettingsOut(
        values=values,
        secrets=SecretState(
            github_token=_secret_state(env.github_token),
            push_token=_secret_state(env.push_token),
            llm_api_key=_secret_state(env.llm_api_key),
            secret_key=_secret_state(env.secret_key),
        ),
        metrics_intervals=list(METRICS_INTERVALS),
        alert_presets=list(ALERT_PRESETS),
        traffic_presets=list(TRAFFIC_PRESETS),
        access_log=ctx.logs.access_log_label(),
        uptime_intervals=[
            UptimeIntervalOut(minutes=minutes, label=minutes_label(minutes))
            for minutes in UPTIME_INTERVALS
        ],
    )


def llm_url_error(url: str | None, env: Env) -> str | None:
    """Return an error text if `url` is not allowed for `env`, else None."""
    if url is None:
        return None
    if (error := https_error(url, env.llm_api_key)) is not None:
        return error
    if not is_safe_outbound_url(url, env.docker_host, require_dns=False):
        return "This host is not allowed"
    return None


@router.get("")
def get_settings(ctx: Ctx) -> SettingsOut:
    return settings_out(ctx, load_settings(ctx.engine))


class LlmTestIn(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    llm_url: Annotated[HttpUrl | None, EmptyIsNone] = None
    llm_model: Annotated[ModelName | None, EmptyIsNone] = None


class LlmTestOut(BaseModel):
    latency_ms: int


@router.put("")
def put_settings(values: Settings, ctx: Ctx) -> SettingsOut:
    """Save all settings. Workers reload them on the `settings` bus topic."""
    error = llm_url_error(values.llm_url, ctx.env)
    if error is not None:
        raise validation_error((("body", "llm_url"), error))
    save_settings(ctx.engine, values)
    ctx.bus.publish(Topic.SETTINGS)
    return settings_out(ctx, values)


@router.post("/llm/test")
async def test_llm_settings(body: LlmTestIn, ctx: Ctx) -> LlmTestOut:
    """Run a short probe request against the given LLM URL and model."""
    url, model = body.llm_url, body.llm_model
    if url is None or model is None:
        errors: list[tuple[tuple[str, ...], str]] = []
        if url is None:
            errors.append((("body", "llm_url"), "Give an LLM URL."))
        if model is None:
            errors.append((("body", "llm_model"), "Give an LLM model."))
        raise validation_error(*errors)
    url_error = await asyncio.to_thread(llm_url_error, url, ctx.env)
    if url_error is not None:
        raise validation_error((("body", "llm_url"), url_error))
    try:
        latency_ms = await check_connection(
            url, model, ctx.env.llm_api_key, ctx.env.docker_host
        )
    except LlmConnectionError as error:
        raise HTTPException(502, str(error)) from None
    return LlmTestOut(latency_ms=latency_ms)
