"""Config export and import: the settings and the per-container admin values. No secrets."""

from typing import Annotated, Literal, Self

from fastapi import APIRouter, Body, Response
from fastapi.exceptions import RequestValidationError
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
    ValidationError,
    model_validator,
)
from sqlmodel import Session

from wt import clock
from wt.api.alert_config import AlertConfigIn
from wt.api.deps import Ctx
from wt.api.errors import FieldError, field_errors, validation_error
from wt.api.health_config import HealthConfigIn, uptime_url_error
from wt.api.settings import llm_url_error
from wt.bus import Topic
from wt.config import (
    AlertCount,
    AlertErrorPercent,
    AlertP95Ms,
    CrashWaitMinutes,
    Settings,
    UptimeFailures,
    UptimeInterval,
    UptimeUrl,
    read_settings,
    write_settings,
)
from wt.db import LOCAL_HOST_ID, local_containers
from wt.db.models import Container
from wt.versions.source import SOURCE_PATTERN

router = APIRouter(prefix="/config", tags=["config"])

FORMAT_VERSION = 1
MAX_CONTAINERS = 1000

# "owner/repo" (GitHub) or "dockerhub:namespace/repo" (Docker Hub).
Repo = Annotated[str, StringConstraints(pattern=SOURCE_PATTERN)]


class ContainerConfig(BaseModel):
    """The admin values of one container. Old files have no health or alert fields
    (None).
    """

    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, StringConstraints(min_length=1, max_length=255)]
    release_source: Repo | None
    source_confirmed: bool
    # The health check overrides (see HealthConfigIn).
    uptime_url: UptimeUrl = None
    uptime_interval_minutes: UptimeInterval | None = None
    uptime_failures: UptimeFailures | None = None
    crash_alert: bool | None = None
    crash_wait_minutes: CrashWaitMinutes | None = None
    # The traffic and log alert settings (see AlertConfigIn).
    alert_errors: bool | None = None
    alert_slow: bool | None = None
    alert_log_errors: bool | None = None
    alert_auth: bool | None = None
    alert_error_percent: AlertErrorPercent | None = None
    alert_min_requests: AlertCount | None = None
    alert_p95_ms: AlertP95Ms | None = None
    alert_error_lines: AlertCount | None = None
    alert_failed_logins: AlertCount | None = None


# The health and alert settings of a container: the same names in the row and the file.
_APP_FIELDS = (*HealthConfigIn.model_fields, *AlertConfigIn.model_fields)


class ConfigFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    format_version: Literal[1]
    settings: Settings
    containers: list[ContainerConfig] = Field(max_length=MAX_CONTAINERS)

    @model_validator(mode="after")
    def _unique_names(self) -> Self:
        names = [item.name for item in self.containers]
        if len(names) != len(set(names)):
            raise ValueError("Each container name must be in the file only once")
        return self


@router.get("/export")
def export_config(ctx: Ctx, response: Response) -> ConfigFile:
    """The config as a JSON file download. It has the containers that Docker has now
    and the gone containers with admin values.
    """
    with Session(ctx.engine) as session:
        settings = read_settings(session)
        rows = local_containers(session)
    filename = f"wt-config-{clock.now().date().isoformat()}.json"
    response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    return ConfigFile(
        format_version=FORMAT_VERSION,
        settings=settings,
        containers=[
            ContainerConfig.model_validate(
                {
                    "name": row.name,
                    "release_source": row.release_source,
                    "source_confirmed": row.source_confirmed,
                    **{key: getattr(row, key) for key in _APP_FIELDS},
                }
            )
            for row in rows
            if ctx.inventory.get(row.name) is not None or _has_admin_values(row)
        ],
    )


def _has_admin_values(row: Container) -> bool:
    """True if the admin set a value. A gone container with none is not in the file:
    WT detects its values again when it comes back.
    """
    return row.source_confirmed or any(
        getattr(row, key) is not None for key in _APP_FIELDS
    )


class ImportResult(BaseModel):
    dry_run: bool
    valid: bool
    # The number of settings in the file.
    settings: int
    containers_added: int
    containers_updated: int
    errors: list[FieldError]


def _invalid_import(errors: list[FieldError]) -> ImportResult:
    return ImportResult(
        dry_run=True,
        valid=False,
        settings=0,
        containers_added=0,
        containers_updated=0,
        errors=errors,
    )


@router.post("/import")
def import_config(
    ctx: Ctx, body: Annotated[JsonValue, Body()], dry_run: bool = True
) -> ImportResult:
    """Check the file, then save the settings and the container values in one transaction.

    A dry run gives the counts and the errors and saves nothing. A real import of a
    bad file gives 422. Containers that WT does not know yet get a new row.
    """
    try:
        config = ConfigFile.model_validate(body)
    except ValidationError as error:
        if not dry_run:
            raise RequestValidationError(error.errors()) from None
        return _invalid_import(field_errors(error.errors()))

    url_errors = [
        (("settings", "llm_url"), llm_url_error(config.settings.llm_url, ctx.env))
    ]
    url_errors += [
        (
            ("containers", str(index), "uptime_url"),
            uptime_url_error(item.uptime_url, ctx.env),
        )
        for index, item in enumerate(config.containers)
    ]
    for location, url_error in url_errors:
        if url_error is None:
            continue
        if not dry_run:
            raise validation_error((location, url_error))
        return _invalid_import(
            [FieldError(field=".".join(location), message=url_error)]
        )

    with Session(ctx.engine) as session:
        known = {row.name: row for row in local_containers(session)}
        added = [item for item in config.containers if item.name not in known]
        result = ImportResult(
            dry_run=dry_run,
            valid=True,
            settings=len(Settings.model_fields),
            containers_added=len(added),
            containers_updated=len(config.containers) - len(added),
            errors=[],
        )
        if dry_run:
            return result
        write_settings(session, config.settings)
        for item in config.containers:
            row = known.get(item.name) or Container(
                host_id=LOCAL_HOST_ID, name=item.name
            )
            row.release_source = item.release_source
            row.source_confirmed = item.source_confirmed
            for key in _APP_FIELDS:
                setattr(row, key, getattr(item, key))
            session.add(row)
        session.commit()
    ctx.bus.publish(Topic.SETTINGS)
    return result
