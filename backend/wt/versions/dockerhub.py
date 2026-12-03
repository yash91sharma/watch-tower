"""Docker Hub tags API client. The base URL comes from WT_DOCKERHUB_API_URL (tests use a
fake). Docker Hub has no release notes, so WT gets only the tag names.
"""

from types import TracebackType
from typing import Self

import httpx
from pydantic import BaseModel

from wt.versions.fetch import (
    TIMEOUT_SECONDS,
    USER_AGENT,
    FetchError,
    RateLimitedError,
    parse_json,
    parse_rate_limit_reset,
    request_get,
)

# The most recent tags. Enough for the current tag kinds of an image.
PAGE_SIZE = 100


class DockerHubError(FetchError):
    """A Docker Hub fetch failed."""


class _Tag(BaseModel):
    name: str


class _TagPage(BaseModel):
    results: list[_Tag]


class DockerHub:
    def __init__(self, base_url: str) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url,
            headers={"User-Agent": USER_AGENT},
            timeout=TIMEOUT_SECONDS,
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

    async def tags(self, repo: str) -> list[str]:
        """The newest tags of "namespace/repo", newest first."""
        namespace, _, name = repo.partition("/")
        response = await request_get(
            self._client,
            "Docker Hub",
            DockerHubError,
            f"/v2/namespaces/{namespace}/repositories/{name}/tags",
            params={"page_size": str(PAGE_SIZE), "ordering": "last_updated"},
        )
        if response.status_code == 429:
            raise RateLimitedError("Docker Hub", parse_rate_limit_reset(response))
        if response.status_code == 404:
            raise DockerHubError("The image is not on Docker Hub")
        if response.status_code != 200:
            raise DockerHubError(f"Docker Hub answered HTTP {response.status_code}")
        page = parse_json(
            response, _TagPage.model_validate_json, "Docker Hub", DockerHubError
        )
        return [tag.name for tag in page.results]

    async def close(self) -> None:
        await self._client.aclose()
