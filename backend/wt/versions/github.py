"""GitHub releases API client. The base URL comes from WT_GITHUB_API_URL (tests use a fake)."""

from dataclasses import dataclass
from types import TracebackType
from typing import Self

import httpx
from pydantic import BaseModel, SecretStr, TypeAdapter

from wt.versions.fetch import (
    TIMEOUT_SECONDS,
    USER_AGENT,
    FetchError,
    RateLimitedError,
    parse_json,
    parse_rate_limit_reset,
    request_get,
)
from wt.versions.rules import Release


class GitHubError(FetchError):
    """A GitHub fetch failed."""


@dataclass(frozen=True)
class Fetched:
    release: Release
    etag: str | None


class NotModified:
    """304: the latest release did not change since the ETag."""


class NoRelease:
    """404: the repo has no release (or does not exist)."""


NOT_MODIFIED = NotModified()
NO_RELEASE = NoRelease()
Latest = Fetched | NotModified | NoRelease


class _ReleaseJson(BaseModel):
    tag_name: str
    body: str | None = None
    draft: bool = False
    prerelease: bool = False

    def release(self) -> Release:
        return Release(self.tag_name, self.body or "", self.draft, self.prerelease)


_RELEASE_LIST = TypeAdapter(list[_ReleaseJson])


class GitHub:
    def __init__(self, base_url: str, token: SecretStr | None) -> None:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": USER_AGENT,
        }
        if token is not None:
            headers["Authorization"] = f"Bearer {token.get_secret_value()}"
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

    async def latest(self, repo: str, etag: str | None) -> Latest:
        """GET /repos/{repo}/releases/latest. GitHub skips drafts and pre-releases."""
        headers = {"If-None-Match": etag} if etag else {}
        response = await self._get(
            f"/repos/{repo}/releases/latest",
            headers=headers,
            ok_statuses=(200, 304, 404),
        )
        if response.status_code == 304:
            return NOT_MODIFIED
        if response.status_code == 404:
            return NO_RELEASE
        release = parse_json(
            response, _ReleaseJson.model_validate_json, "GitHub", GitHubError
        ).release()
        return Fetched(release, response.headers.get("ETag"))

    async def releases(self, repo: str) -> list[Release]:
        """One page (100) of releases, newest first."""
        response = await self._get(
            f"/repos/{repo}/releases",
            params={"per_page": "100"},
            ok_statuses=(200,),
        )
        return [
            item.release()
            for item in parse_json(
                response, _RELEASE_LIST.validate_json, "GitHub", GitHubError
            )
        ]

    async def close(self) -> None:
        await self._client.aclose()

    async def _get(
        self,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        params: dict[str, str] | None = None,
        ok_statuses: tuple[int, ...],
    ) -> httpx.Response:
        response = await request_get(
            self._client, "GitHub", GitHubError, path, headers=headers, params=params
        )
        if _is_rate_limited(response):
            raise RateLimitedError("GitHub", parse_rate_limit_reset(response))
        if response.status_code not in ok_statuses:
            raise GitHubError(f"GitHub answered HTTP {response.status_code}")
        return response


def _is_rate_limited(response: httpx.Response) -> bool:
    """True when GitHub reports a primary (x-ratelimit-remaining=0) or secondary (Retry-After) limit."""
    if response.status_code not in (403, 429):
        return False
    return (
        response.headers.get("Retry-After", "").isdigit()
        or response.headers.get("x-ratelimit-remaining") == "0"
    )
