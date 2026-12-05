"""/api/settings: the UI settings and the secret state."""

from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict

from wt.alerts.presets import ALERT_PRESETS, AlertPresetOut
from wt.api.deps import Ctx
from wt.bus import Topic
from wt.config import (
    METRICS_INTERVALS,
    EmptyIsNone,
    Env,
    HttpUrl,
    ModelName,
    Settings,
    load_settings,
    save_settings,
)
from wt.llm.client import LlmConnectionError, check_connection
from wt.net import is_safe_outbound_url

router = APIRouter(prefix="/settings", tags=["settings"])

SecretValue = Literal["set", "not set"]


class SecretState(BaseModel):
    """Env vars set the secrets. The UI shows only if each one is set."""

    github_token: SecretValue
    push_token: SecretValue
    llm_api_key: SecretValue
    secret_key: SecretValue


class SettingsOut(BaseModel):
    values: Settings
    secrets: SecretState
    # The values that the admin can select for `metrics_interval_seconds`.
    metrics_intervals: list[int]
    # The presets that the admin can select for `alert_preset`.
    alert_presets: list[AlertPresetOut]


def _secret_state(value: object) -> SecretValue:
    return "not set" if value is None else "set"


def settings_out(env: Env, values: Settings) -> SettingsOut:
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
    )


def llm_url_error(url: str | None, env: Env) -> str | None:
    """Return an error text if `url` is not allowed for `env`, else None."""
    if url is None:
        return None
    if env.llm_api_key is not None and not url.lower().startswith("https://"):
        return "Use https:// when WT_LLM_API_KEY is set."
    if not is_safe_outbound_url(url, env.docker_host, require_dns=False):
        return "This host is not allowed"
    return None


@router.get("")
def get_settings(ctx: Ctx) -> SettingsOut:
    return settings_out(ctx.env, load_settings(ctx.engine))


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
        raise RequestValidationError(
            [{"loc": ("body", "llm_url"), "msg": error, "type": "value_error"}]
        )
    save_settings(ctx.engine, values)
    ctx.bus.publish(Topic.SETTINGS)
    return settings_out(ctx.env, values)


@router.post("/llm/test")
async def test_llm_settings(body: LlmTestIn, ctx: Ctx) -> LlmTestOut:
    """Run a short probe request against the given LLM URL and model."""
    url, model = body.llm_url, body.llm_model
    if url is None or model is None:
        errors: list[dict[str, object]] = []
        if url is None:
            errors.append(
                {
                    "loc": ("body", "llm_url"),
                    "msg": "Give an LLM URL.",
                    "type": "value_error",
                }
            )
        if model is None:
            errors.append(
                {
                    "loc": ("body", "llm_model"),
                    "msg": "Give an LLM model.",
                    "type": "value_error",
                }
            )
        raise RequestValidationError(errors)
    url_error = llm_url_error(url, ctx.env)
    if url_error is not None:
        raise RequestValidationError(
            [{"loc": ("body", "llm_url"), "msg": url_error, "type": "value_error"}]
        )
    try:
        latency_ms = await check_connection(
            url, model, ctx.env.llm_api_key, ctx.env.docker_host
        )
    except LlmConnectionError as error:
        raise HTTPException(502, str(error)) from None
    return LlmTestOut(latency_ms=latency_ms)
