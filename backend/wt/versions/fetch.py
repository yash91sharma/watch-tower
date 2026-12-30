"""Shared parts of the release source clients (GitHub, Docker Hub): HTTP, JSON and rate limits."""

import re
from collections.abc import Callable
from datetime import datetime, timedelta
from importlib.metadata import version
from types import TracebackType
from typing import Self

import httpx
from pydantic import ValidationError

from wt import clock

TIMEOUT_SECONDS = 30
# The longest wait (seconds). The GitHub limit is for each hour.
MAX_RATE_LIMIT_SECONDS = 3600
_NUMBER = re.compile(r"[0-9]{1,15}")
# The version of the installed WT package (pyproject.toml).
USER_AGENT = f"watch-tower/{version('wt')}"


class FetchError(Exception):
    """The fetch failed. WT saves the text in repo_cache.error."""


class RateLimitedError(FetchError):
    """Rate limit: the check run tries again after `reset_at`."""

    def __init__(self, service: str, reset_at: datetime) -> None:
        super().__init__(f"{service} rate limit until {reset_at.isoformat()}")
        self.service = service
        self.reset_at = reset_at


def parse_rate_limit_reset(response: httpx.Response) -> datetime:
    """When a rate limit ends: Retry-After, else X-RateLimit-Reset, else in 1 minute.
    At most MAX_RATE_LIMIT_SECONDS from now.
    """
    now = clock.now()
    seconds = 60.0
    retry_after = response.headers.get("Retry-After", "")
    reset = response.headers.get("X-RateLimit-Reset", "")
    if _NUMBER.fullmatch(retry_after):
        seconds = int(retry_after)
    elif _NUMBER.fullmatch(reset):
        seconds = int(reset) - now.timestamp()
    return now + timedelta(seconds=min(seconds, MAX_RATE_LIMIT_SECONDS))


async def request_get(
    client: httpx.AsyncClient,
    service: str,
    error_cls: type[FetchError],
    path: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict[str, str] | None = None,
) -> httpx.Response:
    """GET `path` and turn transport failures into `error_cls`."""
    try:
        return await client.get(path, headers=headers, params=params)
    except httpx.HTTPError as error:
        raise error_cls(f"{service} request failed: {type(error).__name__}") from None


def parse_json[T](
    response: httpx.Response,
    validate: Callable[[bytes], T],
    service: str,
    error_cls: type[FetchError],
) -> T:
    """Validate a JSON response body or raise `error_cls`."""
    try:
        return validate(response.content)
    except ValidationError:
        raise error_cls(f"{service} sent data that WT cannot read") from None


class AsyncApiClient:
    """Shared async HTTP client lifecycle for release source clients."""

    def __init__(self, base_url: str, headers: dict[str, str]) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url, headers=headers, timeout=TIMEOUT_SECONDS
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.close()

    async def close(self) -> None:
        await self._client.aclose()
