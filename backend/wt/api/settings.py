"""/api/settings: the UI settings and the secret state."""

from typing import Literal

from fastapi import APIRouter
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel

from wt.api.deps import Ctx
from wt.bus import Topic
from wt.config import (
    METRICS_INTERVALS,
    Env,
    Settings,
    load_settings,
    save_settings,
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


class SettingsOut(BaseModel):
    values: Settings
    secrets: SecretState
    # The values that the admin can select for `metrics_interval_seconds`.
    metrics_intervals: list[int]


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
