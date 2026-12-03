"""Tests for wt.llm.client (respx)."""

import json
import socket
from typing import Any

import httpx
import pytest
import respx
from pydantic import SecretStr

from wt.db.models import Severity
from wt.llm.client import LlmResult, complete

pytestmark = pytest.mark.anyio

URL = "http://llm.test:11434"
HTTPS_URL = "https://llm.test:11434"
ENDPOINT = f"{URL}/v1/chat/completions"
HTTPS_ENDPOINT = f"{HTTPS_URL}/v1/chat/completions"
MESSAGES = [{"role": "user", "content": "Release notes"}]


@pytest.fixture(autouse=True)
def resolve_llm_host(monkeypatch: pytest.MonkeyPatch) -> None:
    def resolve(
        host: str, port: object, *args: object, **kwargs: object
    ) -> list[tuple[int, int, int, str, tuple[str, int]]]:
        if host == "llm.test":
            return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("172.18.0.4", 0))]
        raise socket.gaierror("not found")

    monkeypatch.setattr(socket, "getaddrinfo", resolve)


def reply(content: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


async def test_good_reply(caplog: pytest.LogCaptureFixture) -> None:
    content = json.dumps(
        {"severity": "critical", "summary": "Fixes a security problem."}
    )
    with respx.mock:
        route = respx.post(HTTPS_ENDPOINT).mock(return_value=reply(content))

        result = await complete(
            HTTPS_URL, "qwen3:4b", MESSAGES, api_key=SecretStr("s3cret-key")
        )

    assert result == LlmResult(
        severity=Severity.CRITICAL, summary="Fixes a security problem."
    )
    request = route.calls.last.request
    body: dict[str, Any] = json.loads(request.content)
    assert body["model"] == "qwen3:4b"
    assert body["messages"] == MESSAGES
    assert body["temperature"] == 0
    schema = body["response_format"]["json_schema"]
    assert body["response_format"]["type"] == "json_schema"
    assert schema["strict"] is True
    assert schema["schema"]["properties"]["severity"]["enum"] == ["critical", "normal"]
    assert request.headers["Authorization"] == "Bearer s3cret-key"
    assert "s3cret" not in caplog.text


async def test_no_key_sends_no_authorization() -> None:
    content = json.dumps({"severity": "normal", "summary": "New features."})
    with respx.mock:
        route = respx.post(ENDPOINT).mock(return_value=reply(content))

        await complete(URL, "m", MESSAGES, api_key=None)

    assert "Authorization" not in route.calls.last.request.headers


@pytest.mark.parametrize(
    "response",
    [
        httpx.ReadTimeout("timed out"),
        httpx.ConnectError("no server"),
        httpx.Response(500, text="error"),
        httpx.Response(200, text="not json"),
        httpx.Response(200, json={"choices": []}),
        reply("not json"),
        reply(json.dumps({"severity": "high", "summary": "x"})),
        reply(json.dumps({"summary": "no severity"})),
    ],
    ids=[
        "timeout",
        "connect",
        "http-500",
        "bad-body",
        "no-choices",
        "bad-json",
        "bad-enum",
        "missing",
    ],
)
async def test_errors_give_no_result_and_a_warning(
    response: httpx.Response | Exception, caplog: pytest.LogCaptureFixture
) -> None:
    with respx.mock:
        route = respx.post(ENDPOINT)
        if isinstance(response, Exception):
            route.mock(side_effect=response)
        else:
            route.mock(return_value=response)

        result = await complete(URL, "m", MESSAGES, api_key=None)

    assert result is None
    assert "LLM" in caplog.text


@pytest.mark.parametrize(
    ("url", "docker_host", "api_key"),
    [
        ("http://127.0.0.1:11434", None, None),
        ("https://169.254.169.254", None, SecretStr("s3cret-key")),
        ("http://wt-socket-proxy:2375", "tcp://wt-socket-proxy:2375", None),
        ("https://missing.test", None, SecretStr("s3cret-key")),
    ],
)
async def test_blocked_url_sends_nothing(
    url: str,
    docker_host: str | None,
    api_key: SecretStr | None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(url__regex=r".*")

        result = await complete(
            url,
            "m",
            MESSAGES,
            api_key=api_key,
            docker_host=docker_host,
        )

    assert result is None
    assert not route.called
    assert "s3cret" not in caplog.text
    assert "Blocked" in caplog.text


async def test_http_with_api_key_is_blocked(caplog: pytest.LogCaptureFixture) -> None:
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(url__regex=r".*")

        result = await complete(URL, "m", MESSAGES, api_key=SecretStr("s3cret-key"))

    assert result is None
    assert not route.called
    assert "s3cret" not in caplog.text
    assert "https://" in caplog.text


async def test_redirect_is_not_followed() -> None:
    with respx.mock:
        route = respx.post(HTTPS_ENDPOINT).mock(
            return_value=httpx.Response(
                302, headers={"Location": "https://evil.test/steal"}
            )
        )

        result = await complete(
            HTTPS_URL, "m", MESSAGES, api_key=SecretStr("s3cret-key")
        )

    assert result is None
    assert route.call_count == 1
