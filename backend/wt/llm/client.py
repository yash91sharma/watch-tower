"""OpenAI-compatible chat client for a local LLM (Ollama, llama.cpp, LM Studio).

WT asks for JSON that matches a strict schema: {summary, reason, severity}. Transient
errors retry once after 5 seconds. On any final error, WT logs a warning and gives no
result.
"""

import asyncio
import logging
import time
from typing import Annotated, Any, Literal

import httpx
from pydantic import (
    BaseModel,
    BeforeValidator,
    SecretStr,
    StringConstraints,
    ValidationError,
)

from wt import clock
from wt.db.models import Severity
from wt.net import is_safe_outbound_url, safe_async_transport

log = logging.getLogger(__name__)

TIMEOUT_SECONDS = 60
TEST_TIMEOUT_SECONDS = 15
MAX_TOKENS = 512
TEST_MAX_TOKENS = 32
MAX_RETRIES = 1
RETRY_DELAY_SECONDS = 5.0
RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})

RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "update_summary",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "summary": {"type": "string"},
                "reason": {"type": "string"},
                "severity": {
                    "type": "string",
                    "enum": [item.value for item in Severity],
                },
            },
            "required": ["summary", "reason", "severity"],
            "additionalProperties": False,
        },
    },
}

TEST_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "connection_test",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "status": {"type": "string", "enum": ["ok"]},
            },
            "required": ["status"],
            "additionalProperties": False,
        },
    },
}

TEST_MESSAGES = [
    {"role": "system", "content": 'Reply with JSON: {"status": "ok"}.'},
    {"role": "user", "content": "ping"},
]


def _strip_text(value: object) -> object:
    return value.strip() if isinstance(value, str) else value


NonEmptyText = Annotated[
    str, BeforeValidator(_strip_text), StringConstraints(min_length=1)
]


class LlmReply(BaseModel):
    """Strict wire JSON returned by the LLM for an update summary."""

    summary: NonEmptyText
    reason: NonEmptyText
    severity: Severity


class LlmResult(BaseModel):
    severity: Severity
    summary: str
    reason: str = ""


class _TestReply(BaseModel):
    status: Literal["ok"]


class LlmConnectionError(Exception):
    """Safe user-facing error from a short LLM connection test."""


async def _url_error(
    url: str, api_key: SecretStr | None, docker_host: str | None
) -> str | None:
    if api_key is not None and not url.lower().startswith("https://"):
        return "Use https:// when WT_LLM_API_KEY is set."
    if not await asyncio.to_thread(is_safe_outbound_url, url, docker_host):
        return "The LLM host is not allowed."
    return None


def _headers(api_key: SecretStr | None) -> dict[str, str]:
    return {"Authorization": f"Bearer {api_key.get_secret_value()}"} if api_key else {}


def _extract_content(response: httpx.Response) -> str:
    return str(response.json()["choices"][0]["message"]["content"])


async def complete(
    url: str,
    model: str,
    messages: list[dict[str, str]],
    api_key: SecretStr | None,
    docker_host: str | None = None,
) -> LlmResult | None:
    """Ask the LLM. Retry transient errors once after 5 s, or return None on error."""
    error_message = await _url_error(url, api_key, docker_host)
    if error_message is not None:
        log.warning("Blocked the LLM URL: %s", error_message)
        return None
    headers = _headers(api_key)
    body: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": 0,
        "max_tokens": MAX_TOKENS,
        "response_format": RESPONSE_FORMAT,
    }
    for attempt in range(MAX_RETRIES + 1):
        try:
            async with httpx.AsyncClient(
                timeout=TIMEOUT_SECONDS,
                follow_redirects=False,
                trust_env=False,
                transport=safe_async_transport(docker_host),
            ) as client:
                response = await client.post(
                    f"{url}/v1/chat/completions", json=body, headers=headers
                )
            if response.status_code in RETRYABLE_STATUS_CODES:
                if attempt < MAX_RETRIES:
                    await clock.sleep(RETRY_DELAY_SECONDS)
                    continue
                log.warning("LLM request failed: HTTP %s", response.status_code)
                return None
            response.raise_for_status()
            reply = LlmReply.model_validate_json(_extract_content(response))
            log.debug("LLM severity %s: %s", reply.severity.value, reply.reason)
            return LlmResult(
                severity=reply.severity,
                summary=reply.summary,
                reason=reply.reason,
            )
        except httpx.TransportError as error:
            if attempt < MAX_RETRIES:
                await clock.sleep(RETRY_DELAY_SECONDS)
                continue
            log.warning("LLM request failed: %s", type(error).__name__)
        except httpx.HTTPStatusError as error:
            log.warning("LLM request failed: %s", type(error).__name__)
            return None
        except ValidationError:
            log.warning("LLM reply is not usable: the reply does not match the schema")
            return None
        except ValueError, KeyError, IndexError, TypeError:
            # JSON errors are ValueErrors.
            log.warning("LLM reply is not usable: the reply is not valid")
            return None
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
    body: dict[str, Any] = {
        "model": model,
        "messages": TEST_MESSAGES,
        "temperature": 0,
        "max_tokens": TEST_MAX_TOKENS,
        "response_format": TEST_RESPONSE_FORMAT,
    }
    started = time.monotonic()
    try:
        async with httpx.AsyncClient(
            timeout=TEST_TIMEOUT_SECONDS,
            follow_redirects=False,
            trust_env=False,
            transport=safe_async_transport(docker_host),
        ) as client:
            response = await client.post(
                f"{url}/v1/chat/completions", json=body, headers=_headers(api_key)
            )
    except httpx.TimeoutException:
        raise LlmConnectionError("The LLM server timed out.") from None
    except httpx.TransportError:
        raise LlmConnectionError("Cannot connect to the LLM server.") from None
    if 300 <= response.status_code < 400:
        raise LlmConnectionError(
            "The LLM server returned a redirect. Redirects are not allowed."
        )
    if response.status_code in (401, 403):
        raise LlmConnectionError("The LLM server rejected the API key.")
    if response.status_code == 404:
        raise LlmConnectionError("The LLM endpoint or model was not found.")
    if response.status_code >= 400:
        raise LlmConnectionError(
            f"The LLM server returned HTTP {response.status_code}."
        )
    try:
        _TestReply.model_validate_json(_extract_content(response))
    except ValidationError, ValueError, KeyError, IndexError, TypeError:
        raise LlmConnectionError(
            "The LLM reply did not match the expected JSON format."
        ) from None
    return max(0, int((time.monotonic() - started) * 1000))
