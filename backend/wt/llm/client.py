"""OpenAI-compatible chat client for a local LLM (Ollama, llama.cpp, LM Studio).

WT asks for JSON that matches a strict schema: {summary, reason, severity}. Transient
errors retry once after 5 seconds. On any final error, WT logs a warning and gives no
result.
"""

import asyncio
import logging
import re
import time
from dataclasses import dataclass
from typing import Annotated, Any, Literal

import httpx
from pydantic import (
    BaseModel,
    SecretStr,
    StringConstraints,
    ValidationError,
)

from wt import clock
from wt.config import Settings, StripText
from wt.db.models import Severity
from wt.net import is_safe_outbound_url, run_in_dns_thread, safe_async_client

log = logging.getLogger(__name__)

TIMEOUT_SECONDS = 60
TRIAGE_TIMEOUT_SECONDS = 15
TEST_TIMEOUT_SECONDS = 15
MAX_TOKENS = 4096
TRIAGE_MAX_TOKENS = 1024
TEST_MAX_TOKENS = 512
# The most bytes of an answer. The largest good answer (MAX_TOKENS) is much smaller.
MAX_ANSWER_BYTES = 1_000_000
MAX_RETRIES = 1
RETRY_DELAY_SECONDS = 5.0
RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
_THINK_RE = re.compile(r"<think>.*?</think>", re.IGNORECASE | re.DOTALL)
_FENCE_RE = re.compile(r"^```(?:json)?\s*\n(.*?)\n```$", re.IGNORECASE | re.DOTALL)


def _json_schema_format(name: str, properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "json_schema",
        "json_schema": {
            "name": name,
            "strict": True,
            "schema": {
                "type": "object",
                "properties": properties,
                "required": list(properties),
                "additionalProperties": False,
            },
        },
    }


RESPONSE_FORMAT = _json_schema_format(
    "update_summary",
    {
        "summary": {"type": "string"},
        "reason": {"type": "string"},
        "severity": {"type": "string", "enum": [item.value for item in Severity]},
    },
)

TEST_RESPONSE_FORMAT = _json_schema_format(
    "connection_test",
    {"status": {"type": "string", "enum": ["ok"]}},
)

TRIAGE_RESPONSE_FORMAT = _json_schema_format(
    "alert_triage",
    {"cause": {"type": "string"}, "message": {"type": "string"}},
)

PUSH_RESPONSE_FORMAT = _json_schema_format(
    "alert_push",
    {
        "summary": {"type": "string"},
        "lines": {"type": "array", "items": {"type": "string"}},
    },
)

TEST_MESSAGES = [
    {"role": "system", "content": 'Reply with JSON: {"status": "ok"}.'},
    {"role": "user", "content": "ping"},
]


NonEmptyText = Annotated[str, StripText, StringConstraints(min_length=1)]


class LlmReply(BaseModel):
    """Strict wire JSON returned by the LLM for an update summary."""

    summary: NonEmptyText
    reason: NonEmptyText
    severity: Severity


class TriageReply(BaseModel):
    """Strict wire JSON returned by the LLM for an anomaly triage."""

    cause: NonEmptyText
    message: NonEmptyText


class PushReply(BaseModel):
    """Strict wire JSON returned by the LLM for the text of an alert push."""

    summary: NonEmptyText
    # 1 line for each alert of the push, in the same order.
    lines: list[NonEmptyText]


class _TestReply(BaseModel):
    status: Literal["ok"]


@dataclass(frozen=True)
class LlmTarget:
    """The LLM that writes the texts."""

    url: str
    model: str


def llm_target(settings: Settings) -> LlmTarget | None:
    """The LLM to ask, or None when no LLM is set."""
    if not (settings.llm_url and settings.llm_model):
        return None
    return LlmTarget(url=settings.llm_url, model=settings.llm_model)


@dataclass(frozen=True)
class _Request[T: BaseModel]:
    """One kind of LLM request: the reply that WT wants, and the limits."""

    reply: type[T]
    response_format: dict[str, Any]
    timeout: int
    max_tokens: int
    max_retries: int


_SUMMARY_REQUEST = _Request(
    LlmReply, RESPONSE_FORMAT, TIMEOUT_SECONDS, MAX_TOKENS, MAX_RETRIES
)
_TRIAGE_REQUEST = _Request(
    TriageReply,
    TRIAGE_RESPONSE_FORMAT,
    TRIAGE_TIMEOUT_SECONDS,
    TRIAGE_MAX_TOKENS,
    max_retries=0,
)
_PUSH_REQUEST = _Request(
    PushReply,
    PUSH_RESPONSE_FORMAT,
    TRIAGE_TIMEOUT_SECONDS,
    TRIAGE_MAX_TOKENS,
    max_retries=0,
)


class AnswerTooLargeError(httpx.DecodingError):
    """The answer has more than MAX_ANSWER_BYTES. It could fill the memory of WT."""


class LlmNoAnswerError(Exception):
    """The LLM server gave no answer (no connection, or not in time)."""


class LlmConnectionError(Exception):
    """Safe user-facing error from a short LLM connection test."""


def https_error(url: str, api_key: SecretStr | None) -> str | None:
    """The error text if an API key is set and the URL is not https://, else None.

    WT does not send the API key in plain text.
    """
    if api_key is not None and not url.lower().startswith("https://"):
        return "Use https:// when WT_LLM_API_KEY is set."
    return None


async def _url_error(
    url: str, api_key: SecretStr | None, docker_host: str | None
) -> str | None:
    if (error := https_error(url, api_key)) is not None:
        return error
    if not await run_in_dns_thread(is_safe_outbound_url, url, docker_host):
        return "The LLM host is not allowed."
    return None


def _http_client(timeout: int, docker_host: str | None) -> httpx.AsyncClient:
    """An HTTP client with no redirects, no proxy from the env, and the SSRF guard."""
    return safe_async_client(timeout, docker_host)


def _headers(api_key: SecretStr | None) -> dict[str, str]:
    return {"Authorization": f"Bearer {api_key.get_secret_value()}"} if api_key else {}


def _chat_body(
    model: str,
    messages: list[dict[str, str]],
    max_tokens: int,
    response_format: dict[str, Any],
) -> dict[str, Any]:
    return {
        "model": model,
        "messages": messages,
        "temperature": 0,
        "max_tokens": max_tokens,
        "response_format": response_format,
    }


async def _post(
    client: httpx.AsyncClient,
    url: str,
    body: dict[str, Any],
    headers: dict[str, str],
    seconds: float,
) -> httpx.Response:
    """Send the request and read the answer, with a limit for the time and the size.

    The timeout of httpx is only for each read: a server that sends a few bytes now and
    then has no limit. `seconds` is for the full call.
    """
    content = bytearray()
    try:
        async with (
            asyncio.timeout(seconds),
            client.stream("POST", url, json=body, headers=headers) as response,
        ):
            async for chunk in response.aiter_bytes():
                content += chunk
                if len(content) > MAX_ANSWER_BYTES:
                    raise AnswerTooLargeError("The LLM answer is too large")
    except TimeoutError:
        raise httpx.ReadTimeout("No full LLM answer in time") from None
    return httpx.Response(
        response.status_code, content=bytes(content), request=response.request
    )


def _clean_content(text: str) -> str:
    """Remove optional <think> blocks and outer markdown code fences."""
    cleaned = _THINK_RE.sub("", text).strip()
    match = _FENCE_RE.match(cleaned)
    return match.group(1).strip() if match else cleaned


def _extract_choice(response: httpx.Response) -> tuple[str, str | None]:
    choice = response.json()["choices"][0]
    raw = choice["message"]["content"]
    content = "" if raw is None else str(raw)
    finish_reason = choice.get("finish_reason")
    reason = finish_reason if isinstance(finish_reason, str) else None
    return _clean_content(content), reason


async def _complete_json[T: BaseModel](
    request: _Request[T],
    url: str,
    model: str,
    messages: list[dict[str, str]],
    api_key: SecretStr | None,
    docker_host: str | None,
) -> T | None:
    """Send one structured JSON completion request with optional retry on transient errors.

    None: the answer is not usable. Raises LlmNoAnswerError if there is no answer.
    """
    error_message = await _url_error(url, api_key, docker_host)
    if error_message is not None:
        log.warning("Blocked the LLM URL: %s", error_message)
        return None
    headers = _headers(api_key)
    body = _chat_body(model, messages, request.max_tokens, request.response_format)
    async with _http_client(request.timeout, docker_host) as client:
        for attempt in range(request.max_retries + 1):
            try:
                response = await _post(
                    client,
                    f"{url}/v1/chat/completions",
                    body,
                    headers,
                    request.timeout,
                )
                if response.status_code in RETRYABLE_STATUS_CODES:
                    if attempt < request.max_retries:
                        await clock.sleep(RETRY_DELAY_SECONDS)
                        continue
                    log.warning("LLM request failed: HTTP %s", response.status_code)
                    return None
                response.raise_for_status()
                content, finish_reason = _extract_choice(response)
                try:
                    return request.reply.model_validate_json(content)
                except ValidationError:
                    if finish_reason == "length":
                        log.warning(
                            "LLM reply was cut off at max_tokens (%s)",
                            request.max_tokens,
                        )
                    else:
                        log.warning(
                            "LLM reply is not usable: the reply does not match the schema"
                        )
                    return None
            except httpx.TransportError as error:
                if attempt < request.max_retries:
                    await clock.sleep(RETRY_DELAY_SECONDS)
                    continue
                log.warning("LLM request failed: %s", type(error).__name__)
            except httpx.HTTPError as error:
                # HTTPStatusError, and errors that are not transport errors, for example
                # DecodingError (a bad gzip body).
                log.warning("LLM request failed: %s", type(error).__name__)
                return None
            except ValueError, KeyError, IndexError, TypeError:
                # JSON errors are ValueErrors.
                log.warning("LLM reply is not usable: the reply is not valid")
                return None
    raise LlmNoAnswerError


async def complete(
    url: str,
    model: str,
    messages: list[dict[str, str]],
    api_key: SecretStr | None,
    docker_host: str | None = None,
) -> LlmReply | None:
    """Ask the LLM for an update summary. Retry transient errors once after 5 s.

    Raises LlmNoAnswerError if there is no answer.
    """
    reply = await _complete_json(
        _SUMMARY_REQUEST, url, model, messages, api_key, docker_host
    )
    if reply is not None:
        log.debug("LLM severity %s: %s", reply.severity.value, reply.reason)
    return reply


async def complete_triage(
    url: str,
    model: str,
    messages: list[dict[str, str]],
    api_key: SecretStr | None,
    docker_host: str | None = None,
) -> TriageReply | None:
    """Ask the LLM for a 1-line anomaly triage (15 s timeout, no retry)."""
    try:
        return await _complete_json(
            _TRIAGE_REQUEST, url, model, messages, api_key, docker_host
        )
    except LlmNoAnswerError:
        return None


async def complete_push(
    url: str,
    model: str,
    messages: list[dict[str, str]],
    api_key: SecretStr | None,
    docker_host: str | None = None,
) -> PushReply | None:
    """Ask the LLM for the text of an alert push (15 s timeout, no retry)."""
    try:
        return await _complete_json(
            _PUSH_REQUEST, url, model, messages, api_key, docker_host
        )
    except LlmNoAnswerError:
        return None


async def check_connection(
    url: str,
    model: str,
    api_key: SecretStr | None,
    docker_host: str | None = None,
) -> int:
    """Send a short probe request to the LLM and return the round-trip latency in ms."""
    error_message = await _url_error(url, api_key, docker_host)
    if error_message is not None:
        raise LlmConnectionError(error_message)
    body = _chat_body(model, TEST_MESSAGES, TEST_MAX_TOKENS, TEST_RESPONSE_FORMAT)
    started = time.monotonic()
    try:
        async with _http_client(TEST_TIMEOUT_SECONDS, docker_host) as client:
            response = await _post(
                client,
                f"{url}/v1/chat/completions",
                body,
                _headers(api_key),
                TEST_TIMEOUT_SECONDS,
            )
    except httpx.TimeoutException:
        raise LlmConnectionError("The LLM server timed out.") from None
    except httpx.TransportError:
        raise LlmConnectionError("Cannot connect to the LLM server.") from None
    except httpx.DecodingError:
        raise LlmConnectionError(
            "The LLM reply did not match the expected JSON format."
        ) from None
    if 300 <= response.status_code < 400:
        raise LlmConnectionError(
            "The LLM server returned a redirect. Redirects are not allowed."
        )
    status_errors = {
        401: "The LLM server rejected the API key.",
        403: "The LLM server rejected the API key.",
        404: "The LLM endpoint or model was not found.",
    }
    if response.status_code >= 400:
        raise LlmConnectionError(
            status_errors.get(
                response.status_code,
                f"The LLM server returned HTTP {response.status_code}.",
            )
        )
    try:
        content, finish_reason = _extract_choice(response)
    except ValueError, KeyError, IndexError, TypeError:
        log.warning("LLM connection test reply is not valid JSON")
        raise LlmConnectionError(
            "The LLM reply did not match the expected JSON format."
        ) from None
    try:
        _TestReply.model_validate_json(content)
    except ValidationError:
        if finish_reason == "length":
            log.warning(
                "LLM connection test reply was cut off at max_tokens (%s)",
                TEST_MAX_TOKENS,
            )
            raise LlmConnectionError(
                "The LLM reply was cut off before finishing JSON."
            ) from None
        log.warning("LLM connection test reply did not match the schema")
        raise LlmConnectionError(
            "The LLM reply did not match the expected JSON format."
        ) from None
    return max(0, int((time.monotonic() - started) * 1000))
