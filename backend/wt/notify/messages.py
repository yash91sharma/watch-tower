"""Notification texts and input validation (pure). Messages carry a relative WT path."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    StringConstraints,
)

from wt.config import StripText, minutes_label
from wt.db.models import EventKind, Severity, SummaryStatus
from wt.docker.parse import container_path
from wt.health.state import Crash

MAX_BODY = 500

Priority = Literal["high", "default"]

_HEALTH_TITLES = {
    EventKind.BECAME_UNHEALTHY: "{name} is unhealthy",
    EventKind.RESTART_LOOP: "{name} restarts in a loop",
    EventKind.RECOVERED_HEALTH: "{name} is healthy again",
    EventKind.RECOVERED_LOOP: "{name} does not restart now",
    EventKind.DOWN: "{name} is down",
    EventKind.UP: "{name} is up again",
    EventKind.CRASHED: "{name} crashed",
    EventKind.CRASH_RECOVERED: "{name} runs again",
    EventKind.OUT_OF_MEMORY: "{name} ran out of memory",
    EventKind.NOT_STARTED: "{name} did not start",
    EventKind.CRASHED_OFTEN: "{name} crashes often",
    EventKind.CERT_ENDS: "The certificate of {name} ends soon",
}
_PROBLEMS = {
    EventKind.BECAME_UNHEALTHY,
    EventKind.RESTART_LOOP,
    EventKind.DOWN,
    EventKind.CRASHED,
    EventKind.OUT_OF_MEMORY,
    EventKind.NOT_STARTED,
    EventKind.CRASHED_OFTEN,
}
# The name of a health change of WT itself: it has no connection to Docker. Docker does not
# allow a space in a container name.
DOCKER_CONNECTION = "The Docker connection"
# Docker does not allow it in a container name.
_NAME_SEPARATOR = ", "
_MAX_TITLE = 120


def push_path(value: str) -> str:
    """Validate a relative WT path for a notification click."""
    if (
        not value.startswith("/")
        or value.startswith("//")
        or len(value) > 200
        or any(char.isspace() or ord(char) < 32 for char in value)
    ):
        raise ValueError("Give a relative path starting with /")
    return value


PushTitle = Annotated[str, StripText, StringConstraints(min_length=1, max_length=120)]
PushBody = Annotated[
    str,
    StripText,
    StringConstraints(min_length=1, max_length=MAX_BODY),
]
PushPath = Annotated[str, AfterValidator(push_path)]


class PushSendIn(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    title: PushTitle
    body: PushBody
    priority: Priority = "default"
    path: PushPath = "/"

    def to_message(self) -> Message:
        return Message(
            title=self.title,
            body=self.body,
            path=self.path,
            priority=self.priority,
        )


@dataclass(frozen=True)
class UpdateInfo:
    name: str
    from_version: str
    to_version: str
    severity: Severity
    summary: str
    summary_status: SummaryStatus = SummaryStatus.NONE


@dataclass(frozen=True)
class Message:
    title: str
    body: str
    path: str = "/"
    priority: Priority = "default"


def update_message(update: UpdateInfo) -> Message:
    if update.summary:
        body = update.summary
    elif update.summary_status is SummaryStatus.FAILED:
        body = "Update available - summary not available"
    else:
        body = "Release notes are available"
    return _updates_message(
        [update],
        title=f"Update: {update.name} {update.from_version} -> {update.to_version}",
        body=body,
        path=container_path(update.name),
    )


def digest_message(updates: list[UpdateInfo]) -> Message:
    lines = [
        f"{update.name} {update.from_version} -> {update.to_version}"
        + (" (critical)" if update.severity is Severity.CRITICAL else "")
        + (
            " - summary not available"
            if update.summary_status is SummaryStatus.FAILED
            else ""
        )
        for update in updates
    ]
    return _updates_message(
        updates,
        title=f"{len(updates)} updates",
        body="\n".join(lines),
        path="/apps",
    )


def join_names(names: Sequence[str]) -> str:
    """The name of one health change of more than one container: "forgejo, immich-ml"."""
    return _NAME_SEPARATOR.join(names)


def split_names(name: str) -> list[str]:
    """The container names of a health change (see `join_names`)."""
    return name.split(_NAME_SEPARATOR)


def health_message(name: str, kind: EventKind, detail: str | None = None) -> Message:
    """A health change. The body is the detail (for example the HTTP error), else the title.

    More than one container (see `join_names`): the title has their number and names, and
    the message opens the Apps page.
    """
    count = len(split_names(name))
    if name == DOCKER_CONNECTION:
        text, path = _HEALTH_TITLES[kind].format(name=name), "/"
    elif count == 1:
        text, path = _HEALTH_TITLES[kind].format(name=name), container_path(name)
    else:
        text = _HEALTH_TITLES[kind].format(name=f"{count} containers") + f": {name}"
        path = "/apps"
    return Message(
        title=_short(text, _MAX_TITLE),
        body=_short(detail or text),
        path=path,
        priority="high" if kind in _PROBLEMS else "default",
    )


def crash_detail(crash: Crash) -> str:
    """The body of a `CRASHED` message."""
    wait = minutes_label(int(crash.wait.total_seconds() // 60))
    text = f"Exit code {crash.exit_code}. It did not start in {wait}."
    return text + " Out of memory." if crash.oom else text


def cert_detail(end: date) -> str:
    """The body of a `CERT_ENDS` message."""
    return (
        f"End date: {end.isoformat()}. A certificate usually renews before this time. "
        "Look at the log of the reverse proxy."
    )


def resource_alert_message(
    title: str,
    body: str,
    severity: Severity,
    container_name: str | None = None,
) -> Message:
    """Notification message for an opened VM or container resource alert."""
    path = container_path(container_name) if container_name else "/"
    return Message(
        title=title,
        body=_short(body),
        path=path,
        priority="high" if severity is Severity.CRITICAL else "default",
    )


def push_test_message() -> Message:
    """The message of the "Send test notification" button on the Settings page."""
    return Message(
        title="WT test notification",
        body="Web Push works. WT can send notifications.",
        path="/settings",
    )


def _updates_message(
    updates: list[UpdateInfo], title: str, body: str, path: str
) -> Message:
    critical = any(update.severity is Severity.CRITICAL for update in updates)
    return Message(
        title=title,
        body=_short(body),
        path=path,
        priority="high" if critical else "default",
    )


def _short(text: str, limit: int = MAX_BODY) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."
