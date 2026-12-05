"""Unit tests for wt.alerts.triage."""

import json
import socket

import httpx
import pytest
import respx

from wt.alerts.attribute import Attribution
from wt.alerts.detect import SignalFinding
from wt.alerts.triage import (
    MAX_MESSAGE_CHARS,
    build_triage_messages,
    should_skip_triage,
    triage_alert,
    trim_logs,
)
from wt.config import Settings
from wt.db.models import AlertKind, AlertTrigger, Severity

pytestmark = pytest.mark.anyio

LLM_URL = "http://llm.example.com:11434"
SETTINGS = Settings(llm_url=LLM_URL, llm_model="qwen3:4b")


def _finding(kind: AlertKind = AlertKind.VM_CPU) -> SignalFinding:
    return SignalFinding(
        alert_key="vm:cpu",
        kind=kind,
        severity=Severity.CRITICAL,
        trigger=AlertTrigger.THRESHOLD,
        current=88.0,
        baseline=6.0,
        cap=85.0,
        duration_minutes=5,
    )


def _attr(top_container: str | None = "immich_ml") -> Attribution:
    return Attribution(
        top_app="immich" if top_container else None,
        top_container=top_container,
        title="VM CPU high",
        detail="VM CPU 88% for 5 min. Top: immich: 70%.",
        fallback_message="VM CPU is 88% for 5 min. Top app: immich.",
        top_contributors=("immich: 70%",) if top_container else (),
    )


def test_should_skip_triage_guards() -> None:
    assert should_skip_triage(_finding(), "web", 40.0, Settings()) is True
    assert should_skip_triage(_finding(AlertKind.VM_DISK), None, 40.0, SETTINGS) is True
    assert should_skip_triage(_finding(), "web", 93.0, SETTINGS) is True
    assert should_skip_triage(_finding(), "ollama", 40.0, SETTINGS) is True
    assert should_skip_triage(_finding(), "llm.example.com", 40.0, SETTINGS) is True
    assert should_skip_triage(_finding(), None, 40.0, SETTINGS) is False
    assert should_skip_triage(_finding(), "immich_ml", 40.0, SETTINGS) is False


def test_trim_logs_keeps_newest_and_caps_single_long_line() -> None:
    assert trim_logs(["  ", "line 1", "line 2"], limit=20) == "line 1\nline 2"
    assert trim_logs(["old line", "new line"], limit=10) == "new line"
    assert trim_logs(["x" * 30], limit=10) == "x" * 10


def test_build_triage_messages_places_logs_in_user_message() -> None:
    messages = build_triage_messages(_attr("immich_ml"), "ERROR out of memory")
    assert messages[0]["role"] == "system"
    assert "untrusted data" in messages[0]["content"]
    assert messages[1]["role"] == "user"
    assert "ERROR out of memory" in messages[1]["content"]

    no_logs = build_triage_messages(_attr(None), "")
    assert "Recent logs" not in no_logs[1]["content"]


async def test_triage_alert_uses_llm_and_normalizes_long_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def resolve(
        host: str, port: object, *args: object, **kwargs: object
    ) -> list[tuple[int, int, int, str, tuple[str, int]]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("172.18.0.4", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    long_msg = "immich_ml\n" + ("word " * 60)
    reply = httpx.Response(
        200,
        json={
            "choices": [
                {
                    "message": {
                        "content": "<think>checking</think>"
                        + json.dumps({"cause": "face scan", "message": long_msg})
                    }
                }
            ]
        },
    )

    async def fake_logs(name: str) -> list[str]:
        assert name == "immich_ml"
        return ["running face scan"]

    with respx.mock:
        respx.post(f"{LLM_URL}/v1/chat/completions").mock(return_value=reply)
        msg, used = await triage_alert(
            _finding(), _attr(), 50.0, SETTINGS, None, None, fetch_logs=fake_logs
        )

    assert used is True
    assert "\n" not in msg
    assert len(msg) <= MAX_MESSAGE_CHARS
    assert msg.endswith("...")


async def test_triage_alert_short_reply_and_fallback_on_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def resolve(
        host: str, port: object, *args: object, **kwargs: object
    ) -> list[tuple[int, int, int, str, tuple[str, int]]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("172.18.0.4", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    ok_reply = httpx.Response(
        200,
        json={
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "cause": "face scan",
                                "message": "immich_ml uses 70% CPU for face scan.",
                            }
                        )
                    }
                }
            ]
        },
    )
    with respx.mock:
        respx.post(f"{LLM_URL}/v1/chat/completions").mock(return_value=ok_reply)
        msg, used = await triage_alert(_finding(), _attr(), 50.0, SETTINGS, None, None)
    assert used is True
    assert msg == "immich_ml uses 70% CPU for face scan."

    # HTTP 500 -> immediate fallback, no retries.
    with respx.mock:
        route = respx.post(f"{LLM_URL}/v1/chat/completions").mock(
            return_value=httpx.Response(500)
        )
        fb_msg, fb_used = await triage_alert(
            _finding(), _attr(), 50.0, SETTINGS, None, None
        )
    assert route.call_count == 1
    assert fb_used is False
    assert fb_msg == _attr().fallback_message

    # Skipped when LLM is off.
    skip_msg, skip_used = await triage_alert(
        _finding(), _attr(), 50.0, Settings(), None, None
    )
    assert skip_used is False
    assert skip_msg == _attr().fallback_message
