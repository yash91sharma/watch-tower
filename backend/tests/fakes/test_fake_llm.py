"""The fake LLM API of the E2E stack (e2e/fakes/llm)."""

import json
import time

import httpx
import pytest
from fakes.llm.app import create_app

from wt.db.models import Severity
from wt.llm.client import LlmReply

pytestmark = pytest.mark.anyio

CHAT = "/v1/chat/completions"


def client(slow_seconds: float = 0.2) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=create_app("good", slow_seconds))
    return httpx.AsyncClient(transport=transport, base_url="http://llm")


def chat(
    notes: str,
    system: str = "Rate the update.",
    schema_name: str = "update_summary",
) -> dict[str, object]:
    return {
        "model": "fake",
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": notes},
        ],
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": schema_name, "strict": True, "schema": {}},
        },
    }


def result(response: httpx.Response) -> LlmReply:
    content = response.json()["choices"][0]["message"]["content"]
    return LlmReply.model_validate_json(content)


async def test_good_mode_gives_a_reply_that_wt_can_read() -> None:
    async with client() as http:
        normal = await http.post(CHAT, json=chat("- New dark mode"))
        false_pos = await http.post(CHAT, json=chat("- No security issues found."))
        critical = await http.post(CHAT, json=chat("- Fix CVE-2026-1234"))

    assert normal.status_code == false_pos.status_code == critical.status_code == 200
    assert result(normal) == LlmReply(
        severity=Severity.NORMAL,
        summary="Fake LLM summary.",
        reason="Routine changes only.",
    )
    assert result(false_pos).severity is Severity.NORMAL
    assert result(critical) == LlmReply(
        severity=Severity.CRITICAL,
        summary="Fake LLM summary.",
        reason="Fixes a CVE.",
    )


async def test_connection_test_schema_returns_ok_status() -> None:
    async with client() as http:
        response = await http.post(
            CHAT, json=chat("ping", schema_name="connection_test")
        )

    assert response.status_code == 200
    content = response.json()["choices"][0]["message"]["content"]
    assert json.loads(content) == {"status": "ok"}


async def test_fail_next_fails_n_times_then_recovers() -> None:
    async with client() as http:
        control = await http.put("/_control/fail-next", json={"count": 1})
        first = await http.post(CHAT, json=chat("- New dark mode"))
        second = await http.post(CHAT, json=chat("- New dark mode"))

    assert control.status_code == 204
    assert first.status_code == 500
    assert second.status_code == 200
    assert result(second).severity is Severity.NORMAL


async def test_only_the_user_message_sets_the_severity() -> None:
    async with client() as http:
        response = await http.post(
            CHAT, json=chat("- New dark mode", system="A CVE-1 is critical.")
        )

    assert result(response).severity == Severity.NORMAL


async def test_error_mode_gives_500() -> None:
    async with client() as http:
        await http.put("/_control/mode", json={"mode": "error"})
        response = await http.post(CHAT, json=chat("notes"))

    assert response.status_code == 500


async def test_slow_mode_waits_before_the_reply() -> None:
    async with client(slow_seconds=0.2) as http:
        await http.put("/_control/mode", json={"mode": "slow"})
        start = time.monotonic()
        response = await http.post(CHAT, json=chat("notes"))

    assert time.monotonic() - start >= 0.2
    assert response.status_code == 200


async def test_slow_mode_answers_other_requests_at_once() -> None:
    # The health flow runs at the same time as the LLM timeout flow. Its alert pushes ask
    # the LLM too.
    async with client(slow_seconds=5) as http:
        await http.put("/_control/mode", json={"mode": "slow"})
        start = time.monotonic()
        response = await http.post(CHAT, json=chat("alert", schema_name="alert_push"))

    assert time.monotonic() - start < 1
    assert response.status_code == 200


async def test_the_fake_counts_the_requests_and_reset_clears_them() -> None:
    async with client() as http:
        await http.post(CHAT, json=chat("a"))
        await http.post(CHAT, json=chat("b"))
        count = (await http.get("/_control/requests")).json()
        await http.put("/_control/mode", json={"mode": "error"})
        await http.put("/_control/fail-next", json={"count": 2})
        await http.post("/_control/reset")
        after = (await http.get("/_control/requests")).json()
        good = await http.post(CHAT, json=chat("c"))

    assert count == {"count": 2}
    assert after == {"count": 0}
    assert good.status_code == 200


async def test_a_bad_mode_gives_422() -> None:
    async with client() as http:
        response = await http.put("/_control/mode", json={"mode": "fast"})

    assert response.status_code == 422
