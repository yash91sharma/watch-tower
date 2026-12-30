"""Tests for the GitHub rate limit (respx, clock)."""

from collections.abc import AsyncIterator
from datetime import timedelta

import httpx
import pytest
import respx

from wt.clock import FakeClock
from wt.versions.fetch import RateLimitedError
from wt.versions.github import GitHub, GitHubError

pytestmark = pytest.mark.anyio

API = "http://github.test"
LATEST = f"{API}/repos/owner/app/releases/latest"


@pytest.fixture
async def github() -> AsyncIterator[GitHub]:
    client = GitHub(API, token=None)
    yield client
    await client.close()


def limited(clock: FakeClock, status: int = 403, seconds: int = 600) -> httpx.Response:
    reset = int(clock.now().timestamp()) + seconds
    return httpx.Response(
        status, headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(reset)}
    )


@pytest.mark.parametrize("status", [403, 429])
async def test_limit_headers_raise_rate_limited(
    github: GitHub, clock: FakeClock, status: int
) -> None:
    with respx.mock:
        respx.get(LATEST).mock(return_value=limited(clock, status))

        with pytest.raises(RateLimitedError) as error:
            await github.latest("owner/app", etag=None)

    assert error.value.reset_at == clock.now() + timedelta(seconds=600)


async def test_retry_after_raises_rate_limited(
    github: GitHub, clock: FakeClock
) -> None:
    with respx.mock:
        respx.get(LATEST).mock(
            return_value=httpx.Response(429, headers={"Retry-After": "30"})
        )

        with pytest.raises(RateLimitedError) as error:
            await github.latest("owner/app", etag=None)

    assert error.value.reset_at == clock.now() + timedelta(seconds=30)


async def test_403_with_requests_left_is_a_github_error(
    github: GitHub, clock: FakeClock
) -> None:
    with respx.mock:
        respx.get(LATEST).mock(
            return_value=httpx.Response(403, headers={"x-ratelimit-remaining": "10"})
        )

        with pytest.raises(GitHubError) as error:
            await github.latest("owner/app", etag=None)

    assert not isinstance(error.value, RateLimitedError)


async def test_limit_with_no_reset_header_waits_one_minute(
    github: GitHub, clock: FakeClock
) -> None:
    with respx.mock:
        respx.get(LATEST).mock(
            return_value=httpx.Response(403, headers={"x-ratelimit-remaining": "0"})
        )

        with pytest.raises(RateLimitedError) as error:
            await github.latest("owner/app", etag=None)

    assert error.value.reset_at == clock.now() + timedelta(minutes=1)


@pytest.mark.parametrize(
    ("headers", "seconds"),
    [
        ({"Retry-After": "7200"}, 3600),
        ({"x-ratelimit-remaining": "0", "x-ratelimit-reset": "99999999999"}, 3600),
        # Not a number that WT can use: 1 minute, as with no header.
        ({"Retry-After": "9" * 20}, 60),
        ({"x-ratelimit-remaining": "0", "x-ratelimit-reset": "9" * 20}, 60),
    ],
)
async def test_the_wait_is_at_most_one_hour(
    github: GitHub, clock: FakeClock, headers: dict[str, str], seconds: int
) -> None:
    with respx.mock:
        respx.get(LATEST).mock(return_value=httpx.Response(429, headers=headers))

        with pytest.raises(RateLimitedError) as error:
            await github.latest("owner/app", etag=None)

    assert error.value.reset_at == clock.now() + timedelta(seconds=seconds)
