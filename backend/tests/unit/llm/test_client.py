"""Tests for wt.llm.client (respx, clock)."""

import asyncio
import json
import socket
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import httpx
import pytest
import respx
from pydantic import SecretStr

from wt.clock import FakeClock
from wt.config import Settings
from wt.db.models import Severity
from wt.llm.client import (
    MAX_ANSWER_BYTES,
    LlmConnectionError,
    LlmNoAnswerError,
    LlmReply,
    LlmTarget,
    _http_client,  # pyright: ignore[reportPrivateUsage]
    check_connection,
    complete,
    https_error,
    llm_target,
)
from wt.net import _SafeNetworkBackend  # pyright: ignore[reportPrivateUsage]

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


def reply(content: str | None, finish_reason: str = "stop") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "finish_reason": finish_reason,
                    "message": {"content": content},
                }
            ]
        },
    )


def good_content(
    severity: str = "critical",
    summary: str = "Fixes a security problem.",
    reason: str = "Fixes a CVE in auth.",
) -> str:
    return json.dumps({"summary": summary, "reason": reason, "severity": severity})


async def test_good_reply(caplog: pytest.LogCaptureFixture) -> None:
    content = good_content()
    with respx.mock:
        route = respx.post(HTTPS_ENDPOINT).mock(return_value=reply(content))

        result = await complete(
            HTTPS_URL, "qwen3:4b", MESSAGES, api_key=SecretStr("s3cret-key")
        )

    assert result == LlmReply(
        severity=Severity.CRITICAL,
        summary="Fixes a security problem.",
        reason="Fixes a CVE in auth.",
    )
    request = route.calls.last.request
    body: dict[str, Any] = json.loads(request.content)
    assert body["model"] == "qwen3:4b"
    assert body["messages"] == MESSAGES
    assert body["temperature"] == 0
    assert body["max_tokens"] == 4096
    schema = body["response_format"]["json_schema"]
    assert body["response_format"]["type"] == "json_schema"
    assert schema["strict"] is True
    assert list(schema["schema"]["properties"]) == ["summary", "reason", "severity"]
    assert schema["schema"]["required"] == ["summary", "reason", "severity"]
    assert schema["schema"]["properties"]["severity"]["enum"] == ["critical", "normal"]
    assert request.headers["Authorization"] == "Bearer s3cret-key"
    assert "s3cret" not in caplog.text


async def test_no_key_sends_no_authorization() -> None:
    content = good_content(
        severity="normal", summary="New features.", reason="Only adds UI features."
    )
    with respx.mock:
        route = respx.post(ENDPOINT).mock(return_value=reply(content))

        await complete(URL, "m", MESSAGES, api_key=None)

    assert "Authorization" not in route.calls.last.request.headers


@pytest.mark.parametrize(
    "wrapped",
    [
        f"<think>Checking release notes.</think>\n{good_content()}",
        f"```json\n{good_content()}\n```",
    ],
    ids=["think-tags", "markdown-fence"],
)
async def test_strips_think_tags_and_code_fences(wrapped: str) -> None:
    with respx.mock:
        respx.post(ENDPOINT).mock(return_value=reply(wrapped))

        result = await complete(URL, "m", MESSAGES, api_key=None)

    assert result == LlmReply(
        severity=Severity.CRITICAL,
        summary="Fixes a security problem.",
        reason="Fixes a CVE in auth.",
    )


async def test_length_cutoff_logs_specific_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with respx.mock:
        respx.post(ENDPOINT).mock(return_value=reply("", finish_reason="length"))

        result = await complete(URL, "m", MESSAGES, api_key=None)

    assert result is None
    assert "cut off" in caplog.text


@pytest.mark.parametrize(
    "response",
    [
        httpx.ReadTimeout("timed out"),
        httpx.ConnectError("no server"),
        httpx.Response(429, text="rate limit"),
        httpx.Response(500, text="error"),
        httpx.Response(502, text="bad gateway"),
        httpx.Response(503, text="unavailable"),
        httpx.Response(504, text="gateway timeout"),
    ],
    ids=[
        "timeout",
        "connect",
        "http-429",
        "http-500",
        "http-502",
        "http-503",
        "http-504",
    ],
)
async def test_transient_errors_retry_once_after_5_seconds(
    response: httpx.Response | Exception,
    clock: FakeClock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    start = clock.now()
    with respx.mock:
        route = respx.post(ENDPOINT)
        if isinstance(response, Exception):
            route.mock(side_effect=response)
        else:
            route.mock(return_value=response)

        if isinstance(response, Exception):
            with pytest.raises(LlmNoAnswerError):
                await complete(URL, "m", MESSAGES, api_key=None)
        else:
            assert await complete(URL, "m", MESSAGES, api_key=None) is None

    assert route.call_count == 2
    assert clock.now() - start == timedelta(seconds=5)
    assert "LLM" in caplog.text


@pytest.mark.parametrize(
    "first_error",
    [httpx.ReadTimeout("timed out"), httpx.Response(503, text="unavailable")],
    ids=["timeout-then-ok", "http-503-then-ok"],
)
async def test_transient_error_recovers_on_retry(
    first_error: httpx.Response | Exception, clock: FakeClock
) -> None:
    start = clock.now()
    with respx.mock:
        route = respx.post(ENDPOINT).mock(
            side_effect=[first_error, reply(good_content())]
        )

        result = await complete(URL, "m", MESSAGES, api_key=None)

    assert result == LlmReply(
        severity=Severity.CRITICAL,
        summary="Fixes a security problem.",
        reason="Fixes a CVE in auth.",
    )
    assert route.call_count == 2
    assert clock.now() - start == timedelta(seconds=5)


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(400, text="bad request"),
        httpx.Response(401, text="unauthorized"),
        httpx.Response(403, text="forbidden"),
        httpx.Response(404, text="not found"),
        httpx.Response(422, text="unprocessable"),
        httpx.Response(200, text="not json"),
        httpx.Response(200, json={"choices": []}),
        reply("not json"),
        reply(json.dumps({"summary": "x", "reason": "y", "severity": "high"})),
        reply(json.dumps({"summary": "no severity", "reason": "y"})),
        reply(json.dumps({"summary": "   ", "reason": "y", "severity": "normal"})),
        reply(json.dumps({"summary": "x", "reason": "  ", "severity": "normal"})),
    ],
    ids=[
        "http-400",
        "http-401",
        "http-403",
        "http-404",
        "http-422",
        "bad-body",
        "no-choices",
        "bad-json",
        "bad-enum",
        "missing-field",
        "blank-summary",
        "blank-reason",
    ],
)
async def test_non_retryable_errors_fail_fast_with_warning(
    response: httpx.Response, clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    start = clock.now()
    with respx.mock:
        route = respx.post(ENDPOINT).mock(return_value=response)

        result = await complete(URL, "m", MESSAGES, api_key=None)

    assert result is None
    assert route.call_count == 1
    assert clock.now() == start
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


async def test_redirect_is_not_followed(clock: FakeClock) -> None:
    start = clock.now()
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
    assert clock.now() == start


async def test_connection_probe_succeeds(caplog: pytest.LogCaptureFixture) -> None:
    with respx.mock:
        route = respx.post(HTTPS_ENDPOINT).mock(
            return_value=reply(json.dumps({"status": "ok"}))
        )

        latency_ms = await check_connection(
            HTTPS_URL, "qwen3:4b", api_key=SecretStr("s3cret-key")
        )

    assert isinstance(latency_ms, int)
    assert latency_ms >= 0
    assert route.call_count == 1
    request = route.calls.last.request
    body: dict[str, Any] = json.loads(request.content)
    assert body["model"] == "qwen3:4b"
    assert body["temperature"] == 0
    assert body["max_tokens"] == 512
    assert body["response_format"]["json_schema"]["name"] == "connection_test"
    assert request.headers["Authorization"] == "Bearer s3cret-key"
    assert "s3cret" not in caplog.text


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (httpx.ReadTimeout("timed out"), "timed out"),
        (httpx.ConnectError("refused"), "Cannot connect"),
        (
            httpx.Response(302, headers={"Location": "https://evil.test"}),
            "redirect",
        ),
        (httpx.Response(401, text="bad key"), "API key"),
        (httpx.Response(403, text="forbidden"), "API key"),
        (httpx.Response(404, text="not found"), "not found"),
        (httpx.Response(500, text="boom"), "HTTP 500"),
        (httpx.Response(200, text="not json"), "JSON format"),
        (reply("not json"), "JSON format"),
        (reply(json.dumps({"status": "bad"})), "JSON format"),
        (reply("", finish_reason="length"), "cut off"),
        (reply(None, finish_reason="length"), "cut off"),
    ],
    ids=[
        "timeout",
        "connect",
        "redirect",
        "http-401",
        "http-403",
        "http-404",
        "http-500",
        "bad-body",
        "bad-json",
        "bad-schema",
        "length-empty",
        "length-null",
    ],
)
async def test_connection_probe_errors_fail_fast(
    response: httpx.Response | Exception,
    expected: str,
    clock: FakeClock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    start = clock.now()
    with respx.mock:
        route = respx.post(HTTPS_ENDPOINT)
        if isinstance(response, Exception):
            route.mock(side_effect=response)
        else:
            route.mock(return_value=response)

        with pytest.raises(LlmConnectionError, match=expected):
            await check_connection(HTTPS_URL, "m", api_key=SecretStr("s3cret-key"))

    assert route.call_count == 1
    assert clock.now() == start
    assert "s3cret" not in caplog.text


async def test_connection_probe_blocks_unsafe_and_http_with_key() -> None:
    with pytest.raises(LlmConnectionError, match="https://"):
        await check_connection(URL, "m", api_key=SecretStr("s3cret-key"))
    with pytest.raises(LlmConnectionError, match="not allowed"):
        await check_connection("http://127.0.0.1:11434", "m", api_key=None)


def bad_gzip() -> httpx.Response:
    """A reply that says gzip but has no gzip data: httpx raises DecodingError."""
    return httpx.Response(
        200,
        headers={"content-encoding": "gzip"},
        stream=httpx.ByteStream(b"this is not gzip"),
    )


async def test_a_reply_that_cannot_be_decoded_gives_none(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with respx.mock:
        respx.post(ENDPOINT).mock(return_value=bad_gzip())

        result = await complete(URL, "m", MESSAGES, api_key=None)

    assert result is None
    assert "LLM request failed: DecodingError" in caplog.text


async def test_connection_test_with_a_reply_that_cannot_be_decoded() -> None:
    with respx.mock:
        respx.post(ENDPOINT).mock(return_value=bad_gzip())

        with pytest.raises(
            LlmConnectionError,
            match="The LLM reply did not match the expected JSON format.",
        ):
            await check_connection(URL, "m", api_key=None)


@pytest.mark.parametrize(
    ("url", "api_key", "result"),
    [
        (
            "http://llm.test",
            SecretStr("key"),
            "Use https:// when WT_LLM_API_KEY is set.",
        ),
        ("HTTPS://llm.test", SecretStr("key"), None),
        ("http://llm.test", None, None),
    ],
)
def test_https_error_when_an_api_key_is_set(
    url: str, api_key: SecretStr | None, result: str | None
) -> None:
    assert https_error(url, api_key) == result


async def test_the_http_client_has_no_redirects_no_proxy_env_and_the_ssrf_guard() -> (
    None
):
    async with _http_client(15, "tcp://172.20.0.2:2375") as client:
        transport = client._transport  # pyright: ignore[reportPrivateUsage]
        assert isinstance(transport, httpx.AsyncHTTPTransport)
        backend = transport._pool._network_backend  # pyright: ignore[reportPrivateUsage]

        assert client.follow_redirects is False
        assert client.trust_env is False
        assert client.timeout == httpx.Timeout(15)
        assert isinstance(backend, _SafeNetworkBackend)
        assert backend._docker_host == "tcp://172.20.0.2:2375"  # pyright: ignore[reportPrivateUsage]


def test_llm_target_needs_the_url_and_the_model() -> None:
    assert llm_target(Settings()) is None
    assert llm_target(Settings(llm_url=URL)) is None
    assert llm_target(Settings(llm_url=URL, llm_model="qwen3:4b")) == LlmTarget(
        url=URL, model="qwen3:4b"
    )


class Chunks(httpx.AsyncByteStream):
    """An answer that sends spaces with no end. It counts the chunks that WT reads."""

    def __init__(self, size: int, *, wait: bool = False) -> None:
        self.size = size
        self.wait = wait
        self.count = 0

    async def __aiter__(self) -> AsyncIterator[bytes]:
        while True:
            self.count += 1
            yield b" " * self.size
            if self.wait:
                await asyncio.sleep(0.01)  # noqa: TID251  (a slow server)


async def test_a_very_large_answer_is_refused(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Else a bad server can fill the memory of WT."""
    chunks = Chunks(MAX_ANSWER_BYTES // 4)
    with respx.mock:
        route = respx.post(ENDPOINT).mock(
            return_value=httpx.Response(200, stream=chunks)
        )

        assert await complete(URL, "m", MESSAGES, api_key=None) is None

    assert chunks.count == 5
    assert route.call_count == 1
    assert "LLM request failed: AnswerTooLargeError" in caplog.text


async def test_the_time_limit_is_for_the_full_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A server that sends a few bytes now and then must not hold the call."""
    monkeypatch.setattr("wt.llm.client.TEST_TIMEOUT_SECONDS", 0.1)
    with respx.mock:
        respx.post(ENDPOINT).mock(
            return_value=httpx.Response(200, stream=Chunks(1, wait=True))
        )

        async with asyncio.timeout(5):
            with pytest.raises(LlmConnectionError, match="timed out"):
                await check_connection(URL, "m", api_key=None)


async def test_the_connection_test_refuses_a_very_large_answer() -> None:
    with respx.mock:
        respx.post(ENDPOINT).mock(
            return_value=httpx.Response(200, stream=Chunks(MAX_ANSWER_BYTES))
        )

        with pytest.raises(LlmConnectionError, match="expected JSON format"):
            await check_connection(URL, "m", api_key=None)
