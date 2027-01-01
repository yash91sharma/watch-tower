"""Tables. Each SQLModel class is the table and its Pydantic model.

Host data links to a `host` row, so that more hosts can come later. The container key
is (host_id, name): Compose makes a new Docker id on each recreate, but the name stays.
"""

import secrets
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from sqlalchemy import JSON, Column, DateTime, Dialect, Index, UniqueConstraint
from sqlalchemy import Enum as SAEnum
from sqlalchemy.types import TypeDecorator
from sqlmodel import Field, SQLModel

# Names for constraints and indexes. Alembic needs them to change SQLite tables.
SQLModel.metadata.naming_convention = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class UTCDateTime(TypeDecorator[datetime]):
    """A timezone-aware time, stored in UTC. SQLite has no timezone, so WT adds it."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(
        self, value: datetime | None, dialect: Dialect
    ) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("The time must have a timezone")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(
        self, value: datetime | None, dialect: Dialect
    ) -> datetime | None:
        return None if value is None else value.replace(tzinfo=UTC)


def _time(nullable: bool = False, primary_key: bool = False) -> Any:
    """A UTC time column."""
    return Field(
        sa_column=Column(UTCDateTime(), nullable=nullable, primary_key=primary_key)
    )


class Severity(StrEnum):
    CRITICAL = "critical"
    NORMAL = "normal"


class SummaryStatus(StrEnum):
    """How WT got the update summary."""

    NONE = "none"
    OK = "ok"
    FAILED = "failed"


class EventKind(StrEnum):
    """A health state change of a container, or a new image version."""

    BECAME_UNHEALTHY = "became_unhealthy"
    RECOVERED_HEALTH = "recovered_health"
    RESTART_LOOP = "restart_loop"
    RECOVERED_LOOP = "recovered_loop"
    # Uptime check: N failures in a row, then the first success.
    DOWN = "down"
    UP = "up"
    # Crash alert: a crash with no restart in X minutes, then the next start.
    CRASHED = "crashed"
    CRASH_RECOVERED = "crash_recovered"
    # The kernel killed a process of the container. The container can continue to run.
    OUT_OF_MEMORY = "out_of_memory"
    # The container ran before WT started, and it does not run some minutes after.
    NOT_STARTED = "not_started"
    # A crash, and Docker started the container again. Then the alert for many of them.
    CRASH_RESTARTED = "crash_restarted"
    CRASHED_OFTEN = "crashed_often"
    # The certificate of the uptime URL ends soon. The detail has the date (2027-01-15).
    CERT_ENDS = "cert_ends"
    # The container runs a new image. The detail has the versions (for example 1.8.2 → 1.9.0).
    VERSION_CHANGED = "version_changed"


class AlertKind(StrEnum):
    """A resource anomaly or limit alert, or a traffic or log alert of an app."""

    VM_CPU = "vm_cpu"
    VM_MEMORY = "vm_memory"
    VM_LOAD = "vm_load"
    VM_DISK = "vm_disk"
    VM_SWAP = "vm_swap"
    CONTAINER_CPU = "container_cpu"
    CONTAINER_MEMORY = "container_memory"
    # From the access log and the log lines of the app.
    CONTAINER_ERRORS = "container_errors"
    CONTAINER_SLOW = "container_slow"
    CONTAINER_LOG_ERRORS = "container_log_errors"
    CONTAINER_AUTH = "container_auth"


class AlertTrigger(StrEnum):
    """How WT detected a resource alert."""

    THRESHOLD = "threshold"
    ANOMALY = "anomaly"


class NotificationKind(StrEnum):
    """The source of a saved notification."""

    ALERT = "alert"
    HEALTH = "health"
    UPDATE = "update"
    CUSTOM = "custom"


class NotificationPriority(StrEnum):
    """The urgency of a saved notification."""

    HIGH = "high"
    DEFAULT = "default"


def _enum_values(enum_type: type[StrEnum]) -> list[str]:
    return [member.value for member in enum_type]


def _enum(
    enum_type: type[StrEnum],
    primary_key: bool = False,
    default: StrEnum | None = None,
) -> Any:
    """An enum column that stores the values (for example "critical"), not the names."""
    column_type = SAEnum(
        enum_type,
        native_enum=False,
        values_callable=_enum_values,
    )
    column = Column(column_type, nullable=False, primary_key=primary_key)
    return (
        Field(sa_column=column)
        if default is None
        else Field(default=default, sa_column=column)
    )


class Host(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    name: str


class Container(SQLModel, table=True):
    """A container by name. The row stays when the container goes, so that admin values stay."""

    __table_args__ = (UniqueConstraint("host_id", "name"),)

    id: int | None = Field(default=None, primary_key=True)
    host_id: int = Field(foreign_key="host.id", ondelete="CASCADE")
    name: str
    # Null until Docker sees the container (an import adds rows by name).
    docker_id: str | None = None
    compose_project: str | None = None
    image: str | None = None
    tag: str | None = None
    # False for containers with the label wt.enable=false.
    enabled: bool = True
    # "owner/repo" (GitHub) or "dockerhub:namespace/repo" (Docker Hub).
    release_source: str | None = None
    # True after the admin confirms, edits or clears the source. Then the label does not change it.
    source_confirmed: bool = False
    # Health checks. None: no uptime check (URL), or the Settings default (the others).
    uptime_url: str | None = None
    uptime_interval_minutes: int | None = None
    uptime_failures: int | None = None
    crash_alert: bool | None = None
    crash_wait_minutes: int | None = None
    # True if the container ran when WT looked last. When WT starts, it finds the containers
    # that ran before and do not run now. None: WT did not see it run yet.
    was_running: bool | None = None
    # The image id that WT saw last: a new id is a new version (the update check).
    image_id: str | None = None
    # Traffic and log alerts. None: the Settings preset. A number replaces the limit of
    # the preset and its "normal" rule.
    alert_errors: bool | None = None
    alert_slow: bool | None = None
    alert_log_errors: bool | None = None
    alert_auth: bool | None = None
    alert_error_percent: float | None = None
    alert_min_requests: int | None = None
    # The limit of the p75 (the name is from an older version, which used the p95).
    alert_p95_ms: int | None = None
    alert_error_lines: int | None = None
    alert_failed_logins: int | None = None

    @property
    def app_label(self) -> str:
        """The app that the container is a part of: its Compose project, or itself."""
        return self.compose_project or self.name


class RepoCache(SQLModel, table=True):
    """The last release or tag fetch for a release source. Containers with the same key share it."""

    __tablename__ = "repo_cache"  # pyright: ignore[reportAssignmentType]

    repo: str = Field(primary_key=True)
    etag: str | None = None
    latest_tag: str | None = None
    releases: list[dict[str, Any]] = Field(
        default_factory=list, sa_column=Column(JSON, nullable=False)
    )
    fetched_at: datetime | None = _time(nullable=True)
    error: str | None = None


class Update(SQLModel, table=True):
    """An available update of a container to one version."""

    __table_args__ = (UniqueConstraint("container_id", "to_version"),)

    id: int | None = Field(default=None, primary_key=True)
    container_id: int = Field(
        foreign_key="container.id", ondelete="CASCADE", index=True
    )
    from_version: str
    to_version: str
    severity: Severity = _enum(Severity)
    summary: str = ""
    summary_status: SummaryStatus = _enum(SummaryStatus, default=SummaryStatus.NONE)
    severity_reason: str = ""
    release_notes: str
    notified_at: datetime | None = _time(nullable=True)


# WT keeps the events this long (the cleanup worker deletes older ones).
EVENT_MAX_AGE = timedelta(days=30)
# WT keeps resolved resource alerts and notifications this long (matches 30-day charts).
ALERT_MAX_AGE = timedelta(days=30)
NOTIFICATION_MAX_AGE = timedelta(days=30)


class Event(SQLModel, table=True):
    """A health state change or a new version. Kept for EVENT_MAX_AGE."""

    id: int | None = Field(default=None, primary_key=True)
    container_id: int = Field(
        foreign_key="container.id", ondelete="CASCADE", index=True
    )
    kind: EventKind = _enum(EventKind)
    time: datetime = _time()
    # version_changed: the versions ("1.8.2 → 1.9.0"). cert_ends: the date ("2027-01-15").
    detail: str | None = None
    # version_changed: the update check result ("Errors 0.2% → 4.1%"). True if worse.
    impact_label: str | None = None
    impact_worse: bool | None = None


class Setting(SQLModel, table=True):
    """Key-value store for UI settings and internal state (check_status, vapid)."""

    key: str = Field(primary_key=True)
    value: Any = Field(sa_column=Column(JSON, nullable=False))


class MetricTier(StrEnum):
    """The time step of a metric sample. A row has the average of its step."""

    MINUTE = "1m"
    QUARTER = "15m"
    HOUR = "1h"


# WT keeps the rows of each tier this long (the cleanup worker deletes older ones).
METRIC_MAX_AGE = {
    MetricTier.MINUTE: timedelta(hours=24),
    MetricTier.QUARTER: timedelta(days=7),
    MetricTier.HOUR: timedelta(days=30),
}


class VmSample(SQLModel, table=True):
    """The Docker VM values of one step. None: no value in the step (for example the
    first poll has no CPU %). Bytes are int, rates are bytes per second.
    """

    __tablename__ = "vm_sample"  # pyright: ignore[reportAssignmentType]

    host_id: int = Field(foreign_key="host.id", ondelete="CASCADE", primary_key=True)
    tier: MetricTier = _enum(MetricTier, primary_key=True)
    # The start of the step.
    time: datetime = _time(primary_key=True)
    cpu_percent: float | None
    mem_used: int
    mem_total: int
    swap_used: int
    swap_total: int
    load_1: float
    load_5: float
    load_15: float
    disk_used: int
    disk_total: int
    disk_read_bps: float | None
    disk_write_bps: float | None
    # The sum of the containers (WT cannot see the VM network).
    net_rx_bps: float | None
    net_tx_bps: float | None


class ContainerSample(SQLModel, table=True):
    """The values of a container in one step. The key is the container row, so the
    history stays after a recreate. None: no value in the step.
    """

    __tablename__ = "container_sample"  # pyright: ignore[reportAssignmentType]
    # The sparklines and the cleanup read all containers of a tier and time range.
    __table_args__ = (Index(None, "tier", "time"),)

    container_id: int = Field(
        foreign_key="container.id", ondelete="CASCADE", primary_key=True
    )
    tier: MetricTier = _enum(MetricTier, primary_key=True)
    # The start of the step.
    time: datetime = _time(primary_key=True)
    # % of all VM cores.
    cpu_percent: float | None
    mem_used: int
    mem_limit: int
    net_rx_bps: float | None
    net_tx_bps: float | None
    disk_read_bps: float | None
    disk_write_bps: float | None


# The one admin row always has this id, so that there cannot be two admins.
ADMIN_ID = 1
USER_HANDLE_BYTES = 16


class Admin(SQLModel, table=True):
    """The one admin. A reset deletes the row."""

    id: int | None = Field(default=None, primary_key=True)
    password_hash: str
    totp_secret: str
    # The last TOTP step that WT accepted. WT rejects it and older steps (replay).
    last_totp_step: int
    passkey_user_id: str = Field(
        default_factory=lambda: secrets.token_urlsafe(USER_HANDLE_BYTES)
    )


class AuthSession(SQLModel, table=True):
    """A per-tab login session. WT stores only the SHA-256 hashes of the tab and browser tokens."""

    __tablename__ = "session"  # pyright: ignore[reportAssignmentType]

    token_hash: str = Field(primary_key=True)
    browser_hash: str
    created: datetime = _time()
    expires: datetime = _time()
    last_seen: datetime = _time()
    verified_at: datetime = _time()


class PushSubscription(SQLModel, table=True):
    """A browser or PWA Web Push subscription. Secrets are sealed when WT_SECRET_KEY is set."""

    __tablename__ = "push_subscription"  # pyright: ignore[reportAssignmentType]
    __table_args__ = (UniqueConstraint("endpoint_hash"),)

    id: int | None = Field(default=None, primary_key=True)
    endpoint_hash: str
    endpoint: str
    p256dh: str
    auth: str
    label: str
    created: datetime = _time()


class Passkey(SQLModel, table=True):
    """A WebAuthn passkey of the admin."""

    __table_args__ = (UniqueConstraint("credential_id"),)

    id: int | None = Field(default=None, primary_key=True)
    credential_id: str
    public_key: str
    sign_count: int
    rp_id: str
    transports: list[str] = Field(
        default_factory=list, sa_column=Column(JSON, nullable=False)
    )
    backed_up: bool
    label: str
    created: datetime = _time()
    last_used: datetime | None = _time(nullable=True)


class McpToken(SQLModel, table=True):
    """A named Bearer token for the read-only MCP endpoint. WT stores only the SHA-256 hash."""

    __tablename__ = "mcp_token"  # pyright: ignore[reportAssignmentType]
    __table_args__ = (UniqueConstraint("token_hash"),)

    id: int | None = Field(default=None, primary_key=True)
    token_hash: str
    token_prefix: str
    label: str
    allow_logs: bool = False
    created: datetime = _time()
    last_used: datetime | None = _time(nullable=True)


class ResourceAlert(SQLModel, table=True):
    """An active or resolved VM/container resource alert. Kept for ALERT_MAX_AGE after resolve."""

    __tablename__ = "resource_alert"  # pyright: ignore[reportAssignmentType]
    __table_args__ = (
        Index(None, "host_id", "resolved_at"),
        Index(None, "host_id", "alert_key", "started_at"),
    )

    id: int | None = Field(default=None, primary_key=True)
    host_id: int = Field(foreign_key="host.id", ondelete="CASCADE")
    alert_key: str
    kind: AlertKind = _enum(AlertKind)
    severity: Severity = _enum(Severity)
    trigger: AlertTrigger = _enum(AlertTrigger)
    container_name: str | None = None
    app_label: str | None = None
    title: str
    message: str
    detail: str
    llm_used: bool = False
    started_at: datetime = _time()
    resolved_at: datetime | None = _time(nullable=True)
    notified_at: datetime | None = _time(nullable=True)


class Notification(SQLModel, table=True):
    """A saved notification for the header inbox. Kept for NOTIFICATION_MAX_AGE."""

    __table_args__ = (Index(None, "created_at"),)

    id: int | None = Field(default=None, primary_key=True)
    kind: NotificationKind = _enum(NotificationKind)
    priority: NotificationPriority = _enum(NotificationPriority)
    title: str
    body: str
    path: str
    created_at: datetime = _time()
    read_at: datetime | None = _time(nullable=True)


# All tables. Alembic and the tests use it.
metadata = SQLModel.metadata


# The upper limits of the response time ranges (ms). The last range has no limit.
DURATION_LIMITS_MS = (100, 250, 500, 1000, 2500, 5000)
# The longest p75 or p95 that WT can measure: the last range has no upper limit.
MAX_PERCENTILE_MS = DURATION_LIMITS_MS[-1]


def empty_durations() -> list[int]:
    return [0] * (len(DURATION_LIMITS_MS) + 1)


class LogSample(SQLModel, table=True):
    """The log and access log counts of a container in one step. A 15-minute or 1-hour
    row has the sum of its minutes. WT saves a row for each container that it read, also
    with all counts 0. The steps and ages are the same as for the metrics (METRIC_MAX_AGE).
    """

    __tablename__ = "log_sample"  # pyright: ignore[reportAssignmentType]
    __table_args__ = (Index(None, "tier", "time"),)

    container_id: int = Field(
        foreign_key="container.id", ondelete="CASCADE", primary_key=True
    )
    tier: MetricTier = _enum(MetricTier, primary_key=True)
    # The start of the step.
    time: datetime = _time(primary_key=True)
    lines: int = 0
    warnings: int = 0
    errors: int = 0
    requests: int = 0
    status_2xx: int = 0
    status_3xx: int = 0
    status_4xx: int = 0
    status_5xx: int = 0
    # 401 and 403 responses.
    failed_logins: int = 0
    # 502, 503 and 504 responses (also in status_5xx).
    gateway_errors: int = 0
    # The number of requests in each response time range (DURATION_LIMITS_MS). Some requests
    # have no response time, for example WebSocket starts and large uploads (wt.logs.counts).
    durations: list[int] = Field(
        default_factory=empty_durations, sa_column=Column(JSON, nullable=False)
    )


class ErrorSource(StrEnum):
    """Where WT found an error type."""

    LOG = "log"
    REQUEST = "request"


# WT keeps the error types and their counts this long.
ERROR_TYPE_MAX_AGE = timedelta(days=7)


class ErrorType(SQLModel, table=True):
    """Error lines (or failed requests) that give the same text (see wt.logs.error_types)."""

    __tablename__ = "error_type"  # pyright: ignore[reportAssignmentType]
    # The cleanup deletes by last_seen.
    __table_args__ = (UniqueConstraint("container_id", "key"), Index(None, "last_seen"))

    id: int | None = Field(default=None, primary_key=True)
    container_id: int = Field(foreign_key="container.id", ondelete="CASCADE")
    source: ErrorSource = _enum(ErrorSource)
    # SHA-256 of the text (hex).
    key: str
    text: str
    first_seen: datetime = _time()
    last_seen: datetime = _time()


class ErrorTypeCount(SQLModel, table=True):
    """The count of one error type in one hour."""

    __tablename__ = "error_type_count"  # pyright: ignore[reportAssignmentType]
    __table_args__ = (Index(None, "time"),)

    error_type_id: int = Field(
        foreign_key="error_type.id", ondelete="CASCADE", primary_key=True
    )
    # The start of the hour.
    time: datetime = _time(primary_key=True)
    count: int
