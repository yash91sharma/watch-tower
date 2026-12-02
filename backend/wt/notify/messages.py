"""Notification texts (pure). Messages are short and carry a relative WT path."""

from dataclasses import dataclass
from typing import Literal
from urllib.parse import quote

from wt.db.models import EventKind, Severity

MAX_BODY = 500

Priority = Literal["high", "default"]

HEALTH_TITLES = {
    EventKind.BECAME_UNHEALTHY: "{name} is unhealthy",
    EventKind.RESTART_LOOP: "{name} restarts in a loop",
    EventKind.RECOVERED_HEALTH: "{name} is healthy again",
    EventKind.RECOVERED_LOOP: "{name} does not restart now",
}
PROBLEMS = {EventKind.BECAME_UNHEALTHY, EventKind.RESTART_LOOP}


@dataclass(frozen=True)
class UpdateInfo:
    name: str
    from_version: str
    to_version: str
    severity: Severity
    summary: str


@dataclass(frozen=True)
class Message:
    title: str
    body: str
    path: str = "/"
    priority: Priority = "default"


def update_message(update: UpdateInfo) -> Message:
    return _updates_message(
        [update],
        title=f"Update: {update.name} {update.from_version} -> {update.to_version}",
        body=update.summary or "Release notes are available",
        path=f"/containers/{quote(update.name, safe='')}",
    )


def digest_message(updates: list[UpdateInfo]) -> Message:
    lines = [
        f"{update.name} {update.from_version} -> {update.to_version}"
        + (" (critical)" if update.severity is Severity.CRITICAL else "")
        for update in updates
    ]
    return _updates_message(
        updates,
        title=f"{len(updates)} updates",
        body="\n".join(lines),
        path="/apps",
    )


def health_message(name: str, kind: EventKind) -> Message:
    text = HEALTH_TITLES[kind].format(name=name)
    return Message(
        title=text,
        body=text,
        path=f"/containers/{quote(name, safe='')}",
        priority="high" if kind in PROBLEMS else "default",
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


def _short(text: str) -> str:
    return text if len(text) <= MAX_BODY else text[: MAX_BODY - 3] + "..."
