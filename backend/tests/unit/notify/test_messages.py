"""Tests for wt.notify.messages (text snapshots)."""

from datetime import date, timedelta

import pytest

from wt.db.models import EventKind, Severity, SummaryStatus
from wt.health.state import Crash
from wt.notify.messages import (
    DOCKER_CONNECTION,
    Message,
    Priority,
    UpdateInfo,
    cert_detail,
    crash_detail,
    digest_message,
    health_message,
    join_names,
    push_test_message,
    update_message,
)

WEB = UpdateInfo("web", "1.0", "1.2", Severity.NORMAL, "The update adds dark mode.")
DB = UpdateInfo("db", "16.3", "16.4", Severity.CRITICAL, "")
FAILED_WEB = UpdateInfo("web", "1.0", "1.2", Severity.NORMAL, "", SummaryStatus.FAILED)
FAILED_DB = UpdateInfo(
    "db", "16.3", "16.4", Severity.CRITICAL, "", SummaryStatus.FAILED
)


def test_one_update_with_a_summary() -> None:
    assert update_message(WEB) == Message(
        title="Update: web 1.0 -> 1.2",
        body="The update adds dark mode.",
        path="/containers/web",
    )


def test_one_critical_update_with_no_summary() -> None:
    assert update_message(DB) == Message(
        title="Update: db 16.3 -> 16.4",
        body="Release notes are available",
        path="/containers/db",
        priority="high",
    )


def test_one_update_with_failed_summary() -> None:
    assert update_message(FAILED_WEB) == Message(
        title="Update: web 1.0 -> 1.2",
        body="Update available - summary not available",
        path="/containers/web",
    )


def test_digest_marks_failed_summary() -> None:
    assert digest_message([WEB, FAILED_DB]) == Message(
        title="2 updates",
        body=("web 1.0 -> 1.2\ndb 16.3 -> 16.4 (critical) - summary not available"),
        path="/apps",
        priority="high",
    )


def test_digest() -> None:
    assert digest_message([WEB, DB]) == Message(
        title="2 updates",
        body="web 1.0 -> 1.2\ndb 16.3 -> 16.4 (critical)",
        path="/apps",
        priority="high",
    )


def test_digest_with_no_critical_update() -> None:
    message = digest_message([WEB, WEB])

    assert message.priority == "default"
    assert message.path == "/apps"


@pytest.mark.parametrize(
    ("kind", "title", "priority"),
    [
        (EventKind.BECAME_UNHEALTHY, "web is unhealthy", "high"),
        (EventKind.RESTART_LOOP, "web restarts in a loop", "high"),
        (EventKind.RECOVERED_HEALTH, "web is healthy again", "default"),
        (EventKind.RECOVERED_LOOP, "web does not restart now", "default"),
        (EventKind.DOWN, "web is down", "high"),
        (EventKind.UP, "web is up again", "default"),
        (EventKind.CRASHED, "web crashed", "high"),
        (EventKind.CRASH_RECOVERED, "web runs again", "default"),
        (EventKind.OUT_OF_MEMORY, "web ran out of memory", "high"),
        (EventKind.NOT_STARTED, "web did not start", "high"),
        (EventKind.CRASHED_OFTEN, "web crashes often", "high"),
        (EventKind.CERT_ENDS, "The certificate of web ends soon", "default"),
    ],
)
def test_health_messages(kind: EventKind, title: str, priority: Priority) -> None:
    message = health_message("web", kind)

    assert message == Message(
        title=title,
        body=title,
        path="/containers/web",
        priority=priority,
    )


def test_a_health_message_with_a_detail_has_it_as_the_body() -> None:
    message = health_message("web", EventKind.DOWN, "http://web:8080/health: HTTP 502")

    assert message == Message(
        title="web is down",
        body="http://web:8080/health: HTTP 502",
        path="/containers/web",
        priority="high",
    )


def test_a_health_message_of_two_containers_has_their_names() -> None:
    message = health_message(
        join_names(["forgejo", "immich-ml"]), EventKind.NOT_STARTED, "Detail."
    )

    assert message == Message(
        title="2 containers did not start: forgejo, immich-ml",
        body="Detail.",
        path="/apps",
        priority="high",
    )


def test_a_message_of_the_docker_connection_opens_the_overview() -> None:
    message = health_message(DOCKER_CONNECTION, EventKind.DOWN, "Detail.")

    assert message == Message(
        title="The Docker connection is down",
        body="Detail.",
        path="/",
        priority="high",
    )


def test_the_certificate_detail_has_the_end_date() -> None:
    assert cert_detail(date(2027, 1, 15)).startswith("End date: 2027-01-15. ")


def test_a_health_message_of_many_containers_has_a_short_title() -> None:
    names = [f"container-{number}" for number in range(30)]

    message = health_message(join_names(names), EventKind.NOT_STARTED)

    assert message.title.startswith("30 containers did not start: container-0, ")
    assert len(message.title) == 120


@pytest.mark.parametrize(
    ("crash", "text"),
    [
        (
            Crash("web", exit_code=3, oom=False, wait=timedelta(minutes=5)),
            "Exit code 3. It did not start in 5 min.",
        ),
        (
            Crash("web", exit_code=137, oom=True, wait=timedelta(minutes=60)),
            "Exit code 137. It did not start in 1 h. Out of memory.",
        ),
    ],
)
def test_crash_detail(crash: Crash, text: str) -> None:
    assert crash_detail(crash) == text


def test_utf8_title_url_encoded_path_and_short_body() -> None:
    update = UpdateInfo("wéb/1", "1.0", "1.2", Severity.NORMAL, "x" * 2000)

    message = update_message(update)

    assert message.title == "Update: wéb/1 1.0 -> 1.2"
    assert message.path == "/containers/w%C3%A9b%2F1"
    assert len(message.body) <= 500
    assert message.body.endswith("...")


def test_the_test_message() -> None:
    assert push_test_message() == Message(
        title="WT test notification",
        body="Web Push works. WT can send notifications.",
        path="/settings",
    )
