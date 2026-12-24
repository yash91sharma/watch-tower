"""The traffic and log alert settings of one container (the "Alerts for this app" card).
The detail of the container (wt.api.containers) shows them.
"""

from typing import Annotated

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict
from sqlmodel import Session

from wt.alerts.traffic import traffic_rules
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
    # A note for the card. None: the preset is on.
    note: str | None


def alert_config_out(row: Container, settings: Settings) -> AlertConfigOut:
    values = AlertConfigIn.model_validate(
        {key: getattr(row, key) for key in AlertConfigIn.model_fields}
    )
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
    return AlertConfigOut(
        **values.model_dump(),
        defaults=defaults,
        note=OFF_NOTE if rules is None else None,
    )


@router.put("/{name}/alert-config")
def put_alert_config(name: str, body: AlertConfigIn, ctx: Ctx) -> AlertConfigOut:
    """Save the alert settings. The alert monitor uses them at its next minute."""
    with Session(ctx.engine) as session:
        row = get_container(session, name)
        for key in AlertConfigIn.model_fields:
            setattr(row, key, getattr(body, key))
        session.commit()
        return alert_config_out(row, load_settings(ctx.engine))
