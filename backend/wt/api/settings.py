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
from wt.llm.client import (
    LlmConnectionError,
    check_connection,
    https_error,
    llm_target,
)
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


class SettingsDefaultsOut(BaseModel):
    """The UI text of the default of each setting, for its help. For example "6 h"."""

    check_interval_hours: str
    restart_count: str
    restart_window_minutes: str
    llm_url: str
    llm_model: str
    metrics_interval_seconds: str
    alert_preset: str
    traffic_alert_preset: str
    uptime_interval_minutes: str
    uptime_failures: str
    crash_alert: str
    crash_wait_minutes: str


class SettingsSummaryOut(BaseModel):
    """The short summary of the saved values in the header of each Settings section."""

    alerts: str
    health: str
    checks: str
    llm: str
    # The secrets of the Secrets and backup section (the LLM API key is in the LLM section).
    backup: str


def _preset_label(key: str) -> str:
    return next(item.label for item in ALERT_PRESETS if item.key == key)


def settings_summary(values: Settings, secrets: SecretState) -> SettingsSummaryOut:
    """The summary of each Settings section, for example "Uptime every 6 h · Crash alert on"."""
    crash = "on" if values.crash_alert else "off"
    target = llm_target(values)
    backup = [secrets.github_token, secrets.push_token, secrets.secret_key]
    return SettingsSummaryOut(
        alerts=(
            f"System: {_preset_label(values.alert_preset)}"
            f" · Traffic: {_preset_label(values.traffic_alert_preset)}"
        ),
        health=(
            f"Uptime every {minutes_label(values.uptime_interval_minutes)}"
            f" · Crash alert {crash}"
        ),
        checks=(
            f"Updates every {values.check_interval_hours} h"
            f" · Metrics every {values.metrics_interval_seconds} s"
        ),
        llm=target.model if target else "Not set",
        backup=f"{backup.count('set')} of {len(backup)} secrets set",
    )


def default_labels() -> SettingsDefaultsOut:
    """The defaults of the settings as UI texts."""
    base = Settings()
    return SettingsDefaultsOut(
        check_interval_hours=f"{base.check_interval_hours} h",
        restart_count=str(base.restart_count),
        restart_window_minutes=minutes_label(base.restart_window_minutes),
        llm_url=base.llm_url or "Not set",
        llm_model=base.llm_model or "Not set",
        metrics_interval_seconds=f"{base.metrics_interval_seconds} s",
        alert_preset=_preset_label(base.alert_preset),
        traffic_alert_preset=_preset_label(base.traffic_alert_preset),
        uptime_interval_minutes=minutes_label(base.uptime_interval_minutes),
        uptime_failures=str(base.uptime_failures),
        crash_alert="On" if base.crash_alert else "Off",
        crash_wait_minutes=minutes_label(base.crash_wait_minutes),
    )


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
    # The default of each setting, as a UI text.
    defaults: SettingsDefaultsOut
    # The summary of the saved values in the header of each Settings section.
    summary: SettingsSummaryOut


def _secret_state(value: object) -> SecretValue:
    return "not set" if value is None else "set"


def settings_out(ctx: AppContext, values: Settings) -> SettingsOut:
    env = ctx.env
    secrets = SecretState(
        github_token=_secret_state(env.github_token),
        push_token=_secret_state(env.push_token),
        llm_api_key=_secret_state(env.llm_api_key),
        secret_key=_secret_state(env.secret_key),
    )
    return SettingsOut(
        values=values,
        secrets=secrets,
        metrics_intervals=list(METRICS_INTERVALS),
        alert_presets=list(ALERT_PRESETS),
        traffic_presets=list(TRAFFIC_PRESETS),
        access_log=ctx.logs.access_log_label(),
        uptime_intervals=[
            UptimeIntervalOut(minutes=minutes, label=minutes_label(minutes))
            for minutes in UPTIME_INTERVALS
        ],
        defaults=default_labels(),
        summary=settings_summary(values, secrets),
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
