"""Unit tests for wt.alerts.triage: the LLM texts of the alert pushes and the health
messages.
"""

import json
import socket

import httpx
import pytest
import respx

from tests.factories import make_info
from tests.fake_docker import FakeDocker
from wt.alerts.triage import (
    MAX_MESSAGE_CHARS,
    AlertText,
    HealthFacts,
    build_health_messages,
    build_push_messages,
    fetch_container_logs,
    health_summary,
    log_text,
    push_text,
)
from wt.clock import FakeClock
from wt.config import Settings
from wt.docker.logs import LogLine

pytestmark = pytest.mark.anyio

LLM_URL = "http://llm.example.com:11434"
CHAT = f"{LLM_URL}/v1/chat/completions"
SETTINGS = Settings(llm_url=LLM_URL, llm_model="qwen3:4b")
CPU = AlertText(
    title="VM CPU high",
    detail="VM CPU 88% for 5 min. Top: immich: 70%.",
    message="VM CPU is 88% for 5 min. Top app: immich.",
    container_name="immich_ml",
)
ERRORS = AlertText(
    title="photos: requests fail",
    detail="5xx 34% of 120 requests (limit 10%)",
    message="34% of 120 requests failed (5xx) in 10 min.",
    container_name="photos",
)
DISK = AlertText(
    title="VM disk space high",
    detail="Disk 91% used.",
    message="VM disk is 91% used.",
    container_name=None,
)


@pytest.fixture(autouse=True)
def resolve(monkeypatch: pytest.MonkeyPatch) -> None:
    """The LLM host is a private address (allowed for the LLM)."""

    def fake(
        host: str, port: object, *args: object, **kwargs: object
    ) -> list[tuple[int, int, int, str, tuple[str, int]]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("172.18.0.4", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", fake)


def llm_reply(content: dict[str, object] | str) -> httpx.Response:
    text = content if isinstance(content, str) else json.dumps(content)
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})


def test_log_text_puts_the_error_lines_first_and_keeps_max_40_lines() -> None:
    lines = [f"INFO step {index}" for index in range(50)]
    lines[10] = "ERROR: db down"
    lines[45] = "WARN slow"

    text = log_text(lines).split("\n")

    assert len(text) == 40
    assert text[0] == "ERROR: db down"
    assert text[1] == "INFO step 11"
    assert text[-1] == "INFO step 49"
    assert "WARN slow" in text


def test_log_text_keeps_the_newest_error_lines_in_time_order() -> None:
    # The newest lines are the nearest to the problem.
    lines = [f"ERROR {index:02d} {'x' * 290}" for index in range(40)]

    text = log_text(lines).split("\n")

    assert [line[:8] for line in text] == [f"ERROR {i}" for i in range(27, 40)]


def test_log_text_fills_the_room_with_the_newest_other_lines() -> None:
    lines = ["INFO a", "ERROR b", "INFO c", "INFO d"]

    assert log_text(lines, limit=21) == "ERROR b\nINFO c\nINFO d"


def test_log_text_drops_empty_lines_and_cuts_a_long_line() -> None:
    assert log_text(["a", " ", "b"]) == "a\nb"
    assert log_text(["old", "x" * 10], limit=4) == "xxxx"
    assert log_text([]) == ""


def test_build_push_messages_puts_the_data_in_the_user_message() -> None:
    messages = build_push_messages([CPU, ERRORS], {"photos": "ERROR: db down"})

    assert [item["role"] for item in messages] == ["system", "user"]
    assert "untrusted" in messages[0]["content"]
    user = messages[1]["content"]
    assert "Alert 1: VM CPU high" in user
    assert "Alert 2: photos: requests fail" in user
    assert "Values: 5xx 34% of 120 requests (limit 10%)" in user
    assert "Recent logs of photos (error lines first):\nERROR: db down" in user
    # No error types: no line for them.
    assert "Top error types" not in user


def test_build_push_messages_gives_the_top_error_types() -> None:
    alert = AlertText(
        title="wiki: many error lines",
        detail="50 error lines (limit 20)",
        message="50 error lines in 10 min.",
        container_name="wiki",
        error_types=('"disk full" (20 lines, new)', '"timeout" (3 lines)'),
    )

    user = build_push_messages([alert], {})[1]["content"]

    assert 'Top error types: "disk full" (20 lines, new); "timeout" (3 lines)' in user


async def test_push_text_asks_the_llm_1_time_for_all_alerts(
    clock: FakeClock,
) -> None:
    docker = FakeDocker()
    docker.add(make_info("photos"))
    docker.add(make_info("immich_ml"))
    docker.log_lines = {
        "photos": [LogLine(clock.now(), "stderr", "ERROR: db down")],
        "immich_ml": [LogLine(clock.now(), "stdout", "face scan")],
    }
    long_line = "photos\n" + ("word " * 60)
    reply = llm_reply(
        {
            "summary": "The database stopped. photos fails and immich uses more CPU.",
            "lines": ["immich_ml uses 70% CPU.", long_line, "Disk is 91% full."],
        }
    )

    with respx.mock:
        route = respx.post(CHAT).mock(return_value=reply)
        text = await push_text(
            [CPU, ERRORS, DISK],
            SETTINGS,
            None,
            None,
            fetch_logs=lambda name: fetch_container_logs(
                lambda: docker, name, clock.now()
            ),
        )

    assert route.call_count == 1
    body = json.loads(route.calls.last.request.content)
    assert "ERROR: db down" in body["messages"][1]["content"]
    assert "face scan" in body["messages"][1]["content"]
    assert text is not None
    assert (
        text.summary == "The database stopped. photos fails and immich uses more CPU."
    )
    assert text.lines[0] == "immich_ml uses 70% CPU."
    assert "\n" not in text.lines[1]
    assert len(text.lines[1]) <= MAX_MESSAGE_CHARS
    assert text.lines[1].endswith("...")


async def test_push_text_also_for_disk_and_the_llm_container() -> None:
    """No skips: WT asks the LLM for all alerts."""
    llm_app = AlertText("ollama: requests fail", "5xx", "Fixed.", "ollama")
    reply = llm_reply({"summary": "Two problems.", "lines": ["Disk.", "Ollama."]})

    with respx.mock:
        route = respx.post(CHAT).mock(return_value=reply)
        text = await push_text([DISK, llm_app], SETTINGS, None, None)

    assert route.call_count == 1
    assert text is not None
    assert text.lines == ["Disk.", "Ollama."]


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500),
        # 1 line for 2 alerts: WT cannot match the lines to the alerts.
        llm_reply({"summary": "x", "lines": ["only one"]}),
        llm_reply("not json"),
    ],
)
async def test_push_text_gives_none_when_the_llm_fails(
    response: httpx.Response,
) -> None:
    with respx.mock:
        route = respx.post(CHAT).mock(return_value=response)
        text = await push_text([CPU, ERRORS], SETTINGS, None, None)

    assert route.call_count == 1
    assert text is None


async def test_push_text_with_no_llm_asks_nothing() -> None:
    assert await push_text([CPU], Settings(), None, None) is None


async def test_fetch_container_logs_of_a_missing_container(clock: FakeClock) -> None:
    assert await fetch_container_logs(FakeDocker, "missing", clock.now()) == []


FACTS = HealthFacts(
    title="photos-server crashed",
    detail="Exit code 137. It did not start in 5 min. Out of memory.",
    logs=["INFO start", "ERROR: out of memory"],
    counts="Last 10 min: 120 requests, 34 server errors (5xx), 12 error lines.",
    memory="Memory: 1.9 GiB of 2.0 GiB (limit).",
    version="New version 1.8.2 → 1.9.0, 5 min ago.",
    duration=None,
)


def test_build_health_messages_has_all_the_facts() -> None:
    messages = build_health_messages(FACTS)

    user = messages[1]["content"]
    assert "Event: photos-server crashed" in user
    assert "Detail: Exit code 137." in user
    assert "Last 10 min: 120 requests" in user
    assert "Memory: 1.9 GiB of 2.0 GiB (limit)." in user
    assert "New version 1.8.2 → 1.9.0, 5 min ago." in user
    assert "ERROR: out of memory\nINFO start" in user
    assert "lasted" not in user


def test_build_health_messages_with_only_the_event() -> None:
    facts = HealthFacts(
        "photos is up again", None, [], None, None, None, "It lasted 12 min."
    )

    user = build_health_messages(facts)[1]["content"]

    assert user == "Event: photos is up again\nIt lasted 12 min."


async def test_health_summary_uses_the_llm_text() -> None:
    reply = llm_reply(
        {
            "cause": "out of memory",
            "message": "photos-server crashed: out of memory (exit 137), "
            "5 min after the update to 1.9.0.",
        }
    )

    with respx.mock:
        respx.post(CHAT).mock(return_value=reply)
        text = await health_summary(FACTS, SETTINGS, None, None)

    assert text == (
        "photos-server crashed: out of memory (exit 137), 5 min after the update to 1.9.0."
    )


async def test_health_summary_gives_none_with_no_llm_or_an_error() -> None:
    assert await health_summary(FACTS, Settings(), None, None) is None
    with respx.mock:
        respx.post(CHAT).mock(return_value=httpx.Response(500))
        assert await health_summary(FACTS, SETTINGS, None, None) is None


async def test_the_texts_give_none_when_the_llm_server_is_off() -> None:
    """Then WT sends the fixed texts."""
    with respx.mock:
        respx.post(CHAT).mock(side_effect=httpx.ConnectError("no server"))

        assert await push_text([CPU], SETTINGS, None, None) is None
        assert await health_summary(FACTS, SETTINGS, None, None) is None
