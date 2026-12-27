"""The arguments of the MCP tools. The descriptions are for the LLM client."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from wt.mcp.log_lines import DEFAULT_LOG_LINES, MAX_LOG_LINES, LogStream
from wt.metrics.history import RangeKey

ContainerName = Annotated[
    str, Field(min_length=1, max_length=128, description="Exact container name.")
]
TimeRange = Annotated[
    RangeKey, Field(description="Time window: 1h, 6h, 24h, 7d, or 30d.")
]


class _ToolArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class EmptyArgs(_ToolArgs):
    pass


class ListContainersArgs(_ToolArgs):
    project: str | None = Field(
        default=None, description="Compose project name filter."
    )
    state: Literal["all", "running", "stopped"] = Field(
        default="all", description="Filter by container run state."
    )
    health: Literal["all", "healthy", "unhealthy", "starting", "none"] = Field(
        default="all",
        description="Filter by health: the uptime check if the container has one, else the Docker health.",
    )
    has_update: bool | None = Field(
        default=None, description="True to show only containers with updates."
    )


class ContainerDetailArgs(_ToolArgs):
    name: ContainerName
    include_release_notes: bool = Field(
        default=False,
        description="Set true to include truncated release notes text.",
    )


class MetricsSummaryArgs(_ToolArgs):
    range: TimeRange = "24h"
    container: str | None = Field(
        default=None,
        description="Optional container name. Omit for whole-VM summary.",
    )


class ListUpdatesArgs(_ToolArgs):
    severity: Literal["all", "critical", "normal"] = Field(
        default="all", description="Filter updates by severity."
    )


class ListAlertsArgs(_ToolArgs):
    status: Literal["active", "resolved", "all"] = Field(
        default="active", description="Show active, resolved, or all alerts."
    )
    limit: int = Field(
        default=20, ge=1, le=50, description="Maximum alert rows to return."
    )


class ListNotificationsArgs(_ToolArgs):
    kind: Literal["all", "alert", "health", "update", "custom"] = Field(
        default="all", description="Notification source filter."
    )
    unread_only: bool = Field(
        default=False, description="True to show only unread notifications."
    )
    limit: int = Field(
        default=20, ge=1, le=50, description="Maximum notifications to return."
    )


class TrafficSummaryArgs(_ToolArgs):
    range: TimeRange = "24h"


class ErrorTypesArgs(_ToolArgs):
    name: ContainerName
    range: TimeRange = "24h"


class ContainerLogsArgs(_ToolArgs):
    name: ContainerName
    lines: int = Field(
        default=DEFAULT_LOG_LINES,
        ge=1,
        le=MAX_LOG_LINES,
        description="Number of newest matching lines (max 200).",
    )
    since_minutes: int | None = Field(
        default=None,
        ge=1,
        le=10_080,
        description="Optional lookback window in minutes (up to 7 days).",
    )
    stream: LogStream = Field(
        default="all", description="Filter by stdout, stderr, or all."
    )
    filter: str | None = Field(
        default=None,
        max_length=120,
        description="Optional case-insensitive substring filter.",
    )
