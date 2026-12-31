"""WT config.

`Env` holds the env vars: deploy values and secrets. Each secret also reads
`<NAME>_FILE` (Docker secrets). `configure_logging` sets up the log output.
`Settings` holds the UI settings. They are stored as rows in the `setting` table.
"""

import asyncio
import logging
import os
import sys
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Annotated, Any, Literal, get_args

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    field_validator,
)
from pydantic.fields import FieldInfo
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)
from sqlalchemy import Engine
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlmodel import Session, col, select

from wt.alerts.presets import AlertPreset
from wt.bus import Bus, Topic
from wt.crypto import KEYGEN_CMD, MIN_SECRET_KEY_LENGTH
from wt.db.models import MAX_PERCENTILE_MS, Setting
from wt.net import parse_http_url

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR"]


def http_url(value: str) -> str:
    """Check that the URL is a valid http or https base URL. Remove a trailing slash."""
    if parse_http_url(value) is None:
        raise ValueError("Give a valid http:// or https:// URL")
    return value.rstrip("/")


HttpUrl = Annotated[str, AfterValidator(http_url)]

# All secret fields. Each one reads WT_<NAME> or WT_<NAME>_FILE.
SECRET_FIELDS = ("github_token", "push_token", "llm_api_key", "secret_key")


class Env(BaseSettings):
    """Env vars. Read once at start."""

    model_config = SettingsConfigDict(
        env_prefix="WT_", env_ignore_empty=True, frozen=True
    )

    docker_host: str | None = Field(default=None, validation_alias="DOCKER_HOST")
    data_dir: Path = Path("/data")
    log_level: LogLevel = "INFO"
    github_api_url: HttpUrl = "https://api.github.com"
    dockerhub_api_url: HttpUrl = "https://hub.docker.com"
    push_test_url: HttpUrl | None = None

    github_token: SecretStr | None = None
    push_token: SecretStr | None = None
    llm_api_key: SecretStr | None = None
    secret_key: SecretStr | None = None

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper_log_level(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value

    @field_validator(*SECRET_FIELDS, mode="before")
    @classmethod
    def _strip_secret(cls, value: object) -> object:
        if isinstance(value, SecretStr):
            stripped = value.get_secret_value().strip()
            return SecretStr(stripped) if stripped else None
        if isinstance(value, str):
            return value.strip() or None
        return value

    @field_validator("secret_key")
    @classmethod
    def _check_secret_key_length(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and len(value.get_secret_value()) < MIN_SECRET_KEY_LENGTH:
            raise ValueError(
                f"WT_SECRET_KEY must be at least {MIN_SECRET_KEY_LENGTH} characters. "
                f"Generate a key with: {KEYGEN_CMD}"
            )
        return value

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Read init values, env vars and secret files. No .env file."""
        return (init_settings, env_settings, _SecretFiles(settings_cls))


class _SecretFiles(PydanticBaseSettingsSource):
    """Reads each secret from the file in `WT_<NAME>_FILE`."""

    def get_field_value(
        self, field: FieldInfo, field_name: str
    ) -> tuple[Any, str, bool]:
        # Not used: __call__ reads all values.
        return None, field_name, False

    def __call__(self) -> dict[str, Any]:
        values: dict[str, Any] = {}
        for field in SECRET_FIELDS:
            name = f"WT_{field.upper()}"
            path = os.environ.get(f"{name}_FILE")
            if not path:
                continue
            if os.environ.get(name):
                raise ValueError(f"Set {name} or {name}_FILE, not both")
            try:
                secret = Path(path).read_text().strip()
            except OSError as error:
                raise ValueError(f"Cannot read {name}_FILE: {error.strerror}") from None
            if not secret:
                raise ValueError(f"{name}_FILE is empty: {path}")
            values[field] = secret
        return values


class _OneLineFormatter(logging.Formatter):
    """Writes each record on one line. Escapes the newlines in messages and tracebacks."""

    def format(self, record: logging.LogRecord) -> str:
        return super().format(record).replace("\n", "\\n")


def configure_logging(level: LogLevel) -> None:
    """Send all logs to stdout, one line per record: UTC time, level, module, message."""
    formatter = _OneLineFormatter(
        "%(asctime)s.%(msecs)03dZ %(levelname)s %(name)s: %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
    )
    formatter.converter = time.gmtime
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)
    logging.basicConfig(level=level, handlers=[handler], force=True)
    # Suppress httpx/httpcore request logs so push URLs and Bearer headers stay out of logs.
    http_level = max(logging.WARNING, logging.getLogger().level)
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(http_level)


def _strip(value: object) -> object:
    return value.strip() if isinstance(value, str) else value


def _empty_to_none(value: object) -> object:
    """A form sends an empty text for a value that is not set."""
    if isinstance(value, str) and not value.strip():
        return None
    return value


def _text_to_int(value: object) -> object:
    """A form sends a number as text (for example "10")."""
    if isinstance(value, str) and value.strip().isdigit():
        return int(value)
    return value


EmptyIsNone = BeforeValidator(_empty_to_none)
StripText = BeforeValidator(_strip)
ModelName = Annotated[str, StringConstraints(max_length=200)]
# The poll intervals that the admin can select for the resource metrics.
MetricsIntervalValue = Literal[5, 10, 15, 30, 60]
METRICS_INTERVALS: tuple[int, ...] = get_args(MetricsIntervalValue)
MetricsInterval = Annotated[MetricsIntervalValue, BeforeValidator(_text_to_int)]
# The uptime check intervals that the admin can select (minutes): 30 min to 24 h.
UptimeIntervalValue = Literal[30, 60, 360, 720, 1440]
UPTIME_INTERVALS: tuple[int, ...] = get_args(UptimeIntervalValue)
UptimeInterval = Annotated[UptimeIntervalValue, BeforeValidator(_text_to_int)]
# The ranges of the other health check values. The container overrides use them too.
UptimeFailures = Annotated[int, Field(ge=1, le=10)]
CrashWaitMinutes = Annotated[int, Field(ge=1, le=1440)]
# The ranges of the traffic and log alert values of an app (10 minutes).
AlertErrorPercent = Annotated[float, Field(gt=0, le=100)]
AlertCount = Annotated[int, Field(ge=1, le=1_000_000)]
# The limit of the slow alert (p75). WT cannot measure more than MAX_PERCENTILE_MS. A larger
# number becomes MAX_PERCENTILE_MS, and is not an error: an old database or an old export
# file can have one.
AlertP95Ms = Annotated[
    int, Field(ge=1, le=600_000), AfterValidator(lambda ms: min(ms, MAX_PERCENTILE_MS))
]


def _uptime_url(value: str) -> str:
    """An http or https URL with no user name, password or fragment. A query is allowed."""
    if parse_http_url(value, allow_query=True) is None:
        raise ValueError("Give an http or https URL with no user name or password")
    return value


def _strip_or_none(value: object) -> object:
    """Strip a text. An empty text is None."""
    if isinstance(value, str):
        return value.strip() or None
    return value


_UptimeUrlText = Annotated[
    str, StringConstraints(max_length=500), AfterValidator(_uptime_url)
]
# The URL of an uptime check. Empty or None: no check.
UptimeUrl = Annotated[_UptimeUrlText | None, BeforeValidator(_strip_or_none)]


def minutes_label(minutes: int) -> str:
    """The UI text of a time in minutes: "30 min", or "6 h" for whole hours."""
    if minutes % 60 == 0:
        return f"{minutes // 60} h"
    return f"{minutes} min"


class Settings(BaseModel):
    """UI settings. The admin changes them in the UI. Secrets are env vars (`Env`)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    # Upper limits: big numbers make no sense, and a very big one loads back from SQLite
    # as a float that is not a valid int (then each settings read fails).
    check_interval_hours: int = Field(default=24, ge=1, le=720)
    # Restart loop: N or more restarts in M minutes.
    restart_count: int = Field(default=3, ge=2, le=100)
    restart_window_minutes: int = Field(default=10, ge=1, le=1440)
    llm_url: Annotated[HttpUrl | None, EmptyIsNone] = None
    llm_model: Annotated[ModelName | None, EmptyIsNone] = None
    # How often WT gets the CPU, memory, network and disk values (seconds).
    metrics_interval_seconds: MetricsInterval = 10
    # Resource anomaly alert sensitivity preset (off, low, medium, high).
    alert_preset: AlertPreset = "medium"
    # Traffic and log alert preset (off, low, medium, high).
    traffic_alert_preset: AlertPreset = "medium"
    # Uptime check defaults: the interval, and N failures in a row before "down".
    uptime_interval_minutes: UptimeInterval = 360
    uptime_failures: UptimeFailures = 3
    # Crash alert defaults: on or off, and X minutes to wait for a restart.
    crash_alert: bool = True
    crash_wait_minutes: CrashWaitMinutes = 5


def read_settings(session: Session) -> Settings:
    """Read the settings in `session`. A setting with no row has its default."""
    rows = session.exec(
        select(Setting).where(col(Setting.key).in_(Settings.model_fields))
    ).all()
    values = {row.key: row.value for row in rows}
    return Settings.model_validate(values)


def load_settings(engine: Engine) -> Settings:
    """Read the settings. A setting with no row has its default."""
    with Session(engine) as session:
        return read_settings(session)


def save_settings(engine: Engine, settings: Settings) -> None:
    """Save all settings, one row per setting."""
    with Session(engine) as session:
        write_settings(session, settings)
        session.commit()


def write_settings(session: Session, settings: Settings) -> None:
    """Upsert all settings rows in `session`. The caller commits."""
    rows = [
        {"key": key, "value": value} for key, value in settings.model_dump().items()
    ]
    stmt = sqlite_insert(Setting).values(rows)
    stmt = stmt.on_conflict_do_update(
        index_elements=["key"], set_={"value": stmt.excluded.value}
    )
    session.exec(stmt)


async def watch_settings(
    engine: Engine, bus: Bus, on_change: Callable[[Settings], Awaitable[None]]
) -> None:
    """Reload settings on every `Topic.SETTINGS` event and await `on_change` with them."""
    with bus.subscribe([Topic.SETTINGS]) as subscription:
        while True:
            await subscription.get()
            await on_change(await asyncio.to_thread(load_settings, engine))
