"""Health checks API of one container: the config (uptime check, crash alert) and the
"Check now" button. The detail of the container (wt.api.containers) shows both.
"""

import asyncio
from datetime import datetime
from typing import Annotated, Final
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlmodel import Session

from wt.api.deps import Ctx, get_container
from wt.api.errors import validation_error
from wt.config import (
    UPTIME_INTERVALS,
    CrashWaitMinutes,
    EmptyIsNone,
    Env,
    Settings,
    UptimeFailures,
    UptimeInterval,
    UptimeUrl,
    load_settings,
    minutes_label,
)
from wt.db.models import Container
from wt.health.config import health_config
from wt.health.uptime import UptimeCheck, UptimeState
from wt.net import is_safe_outbound_url

router = APIRouter(prefix="/containers", tags=["containers"])

# The UI text of each uptime state (the badge and the card).
UPTIME_LABELS: Final[dict[UptimeState, str]] = {
    "pending": "Uptime pending",
    "up": "Up",
    "down": "Down",
}


class HealthConfigIn(BaseModel):
    """The overrides of one container. None: no URL, or the Settings default."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    # The form sends the text of each input. An empty text is None.
    uptime_url: UptimeUrl = None
    uptime_interval_minutes: Annotated[UptimeInterval | None, EmptyIsNone] = None
    uptime_failures: Annotated[UptimeFailures | None, EmptyIsNone] = None
    crash_alert: Annotated[bool | None, EmptyIsNone] = None
    crash_wait_minutes: Annotated[CrashWaitMinutes | None, EmptyIsNone] = None


class IntervalOption(BaseModel):
    # None: the Settings default.
    minutes: int | None
    label: str


class CrashAlertOption(BaseModel):
    # None: the Settings default.
    value: bool | None
    label: str


class HealthConfigOut(HealthConfigIn):
    """The overrides, with the options and default labels for the UI."""

    interval_options: list[IntervalOption]
    failures_default_label: str
    crash_alert_options: list[CrashAlertOption]
    crash_wait_default_label: str
    # The values that WT uses, for the section header. For example "Uptime every 6 h ·
    # Crash alert on".
    summary: str


class UptimeOut(BaseModel):
    state: UptimeState
    label: str
    # The last result, for example "HTTP 200". None before the first check.
    detail: str | None
    last_checked: datetime | None


def _summary(row: Container, settings: Settings) -> str:
    config = health_config(row, settings)
    minutes = int(config.uptime_interval.total_seconds() // 60)
    uptime = (
        f"Uptime every {minutes_label(minutes)}"
        if config.uptime_url
        else "No uptime check"
    )
    crash = "off" if config.crash_wait is None else "on"
    return f"{uptime} · Crash alert {crash}"


def health_config_out(row: Container, settings: Settings) -> HealthConfigOut:
    default_interval = minutes_label(settings.uptime_interval_minutes)
    default_crash = "on" if settings.crash_alert else "off"
    overrides = HealthConfigIn.model_validate(row, from_attributes=True)
    return HealthConfigOut(
        **overrides.model_dump(),
        interval_options=[
            IntervalOption(minutes=None, label=f"Default ({default_interval})"),
            *(
                IntervalOption(minutes=minutes, label=minutes_label(minutes))
                for minutes in UPTIME_INTERVALS
            ),
        ],
        failures_default_label=f"Default ({settings.uptime_failures})",
        crash_alert_options=[
            CrashAlertOption(value=None, label=f"Default ({default_crash})"),
            CrashAlertOption(value=True, label="On"),
            CrashAlertOption(value=False, label="Off"),
        ],
        crash_wait_default_label=(
            f"Default ({minutes_label(settings.crash_wait_minutes)})"
        ),
        summary=_summary(row, settings),
    )


def uptime_out(check: UptimeCheck | None) -> UptimeOut | None:
    if check is None:
        return None
    return UptimeOut(
        state=check.state,
        label=UPTIME_LABELS[check.state],
        detail=check.last.detail if check.last else None,
        last_checked=check.last.time if check.last else None,
    )


def uptime_url_error(url: str | None, env: Env) -> str | None:
    """An error text if WT blocks the host of `url` (loopback, link-local, socket proxy)."""
    if url is None:
        return None
    # The query is allowed in an uptime URL, but not in the check.
    without_query = urlsplit(url)._replace(query="").geturl()
    if not is_safe_outbound_url(without_query, env.docker_host, require_dns=False):
        return "This host is not allowed"
    return None


@router.put("/{name}/health-config")
def put_health_config(name: str, body: HealthConfigIn, ctx: Ctx) -> HealthConfigOut:
    """Save the overrides. The health worker uses them at its next tick (30 s)."""
    if (error := uptime_url_error(body.uptime_url, ctx.env)) is not None:
        raise validation_error((("body", "uptime_url"), error))
    with Session(ctx.engine) as session:
        row = get_container(session, name)
        row.sqlmodel_update(body)
        session.commit()
        return health_config_out(row, load_settings(ctx.engine))


@router.post("/{name}/uptime-check")
async def post_uptime_check(name: str, ctx: Ctx) -> UptimeOut:
    """Run the uptime check now. It counts like a scheduled check (it can notify)."""

    def find() -> None:
        with Session(ctx.engine) as session:
            get_container(session, name)

    await asyncio.to_thread(find)
    out = uptime_out(await ctx.health.check_now(name))
    if out is None:
        raise HTTPException(409, "The container has no uptime URL, or it does not run.")
    return out
