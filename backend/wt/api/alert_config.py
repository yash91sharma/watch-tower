"""The traffic and log alert settings of one container (the "Traffic alerts" and
"Log alerts" sections).
The detail of the container (wt.api.containers) shows them.
"""

from typing import Annotated

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict
from sqlmodel import Session

from wt.alerts.traffic import AppSettings, traffic_rules
from wt.api.deps import Ctx, get_container
from wt.config import (
    AlertCount,
    AlertErrorPercent,
    AlertP95Ms,
    EmptyIsNone,
    Settings,
    load_settings,
)
from wt.db.models import Container
from wt.logs.counts import format_ms

router = APIRouter(prefix="/containers", tags=["containers"])

OFF_NOTE = "The traffic and log alerts are off in Settings."
_OFF_SUMMARY = "Off in Settings"


class AlertConfigIn(BaseModel):
    """The alert settings of one app. None: on, or the number of the Settings preset. A
    number also replaces the "normal" rule of its alert.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    # The form sends the text of each input. An empty text is None.
    alert_errors: Annotated[bool | None, EmptyIsNone] = None
    alert_slow: Annotated[bool | None, EmptyIsNone] = None
    alert_log_errors: Annotated[bool | None, EmptyIsNone] = None
    alert_auth: Annotated[bool | None, EmptyIsNone] = None
    alert_error_percent: Annotated[AlertErrorPercent | None, EmptyIsNone] = None
    alert_min_requests: Annotated[AlertCount | None, EmptyIsNone] = None
    alert_p95_ms: Annotated[AlertP95Ms | None, EmptyIsNone] = None
    alert_error_lines: Annotated[AlertCount | None, EmptyIsNone] = None
    alert_failed_logins: Annotated[AlertCount | None, EmptyIsNone] = None


class AlertDefaultsOut(BaseModel):
    """The placeholder text of each number input, from the Settings preset."""

    error_percent: str
    min_requests: str
    p95_ms: str
    error_lines: str
    failed_logins: str


class AlertConfigOut(AlertConfigIn):
    defaults: AlertDefaultsOut
    # A note for the 2 sections. None: the preset is on.
    note: str | None
    # The alerts that are on, for the section headers. For example "Errors on · Slow off ·
    # Logins on".
    traffic_summary: str
    log_summary: str


def _on_off(name: str, on: bool) -> str:
    return f"{name} {'on' if on else 'off'}"


def alert_config_out(row: Container, settings: Settings) -> AlertConfigOut:
    values = AlertConfigIn.model_validate(row, from_attributes=True)
    app = AppSettings.from_row(row)
    rules = traffic_rules(settings.traffic_alert_preset)
    if rules is None:
        off = "Default (off)"
        defaults = AlertDefaultsOut(
            error_percent=off,
            min_requests=off,
            p95_ms=off,
            error_lines=off,
            failed_logins=off,
        )
        traffic_summary = log_summary = _OFF_SUMMARY
    else:
        factor = f"{rules.normal_factor:g}× normal"
        defaults = AlertDefaultsOut(
            error_percent=f"Default ({rules.error_percent:g}%)",
            min_requests=f"Default ({rules.min_requests})",
            p95_ms=(
                f"Default ({rules.slow_factor:g}× normal, "
                f"at least {format_ms(rules.slow_min_ms)})"
            ),
            error_lines=f"Default ({rules.error_lines}, and {factor})",
            failed_logins=f"Default ({rules.failed_logins}, and {factor})",
        )
        traffic_summary = " · ".join(
            (
                _on_off("Errors", app.errors),
                _on_off("Slow", app.slow),
                _on_off("Logins", app.auth),
            )
        )
        log_summary = _on_off("Error lines", app.log_errors)
    return AlertConfigOut(
        **values.model_dump(),
        defaults=defaults,
        note=OFF_NOTE if rules is None else None,
        traffic_summary=traffic_summary,
        log_summary=log_summary,
    )


@router.put("/{name}/alert-config")
def put_alert_config(name: str, body: AlertConfigIn, ctx: Ctx) -> AlertConfigOut:
    """Save the alert settings. The alert monitor uses them at its next minute."""
    with Session(ctx.engine) as session:
        row = get_container(session, name)
        row.sqlmodel_update(body)
        session.commit()
        return alert_config_out(row, load_settings(ctx.engine))
