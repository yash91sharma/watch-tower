"""Uptime probe: one HTTP GET. Status 200 to 399 is up. No redirects, no body read.

With HTTPS, the result also has the end of the certificate.
"""

import asyncio
import ssl
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import httpx

from wt import clock
from wt.health.uptime import CheckResult
from wt.net import safe_async_client

# The time limit of one check. The timeout of httpx is only for each read, so `probe` also
# has a limit for the full check.
TIMEOUT_SECONDS = 10.0
_BLOCKED = "Blocked outbound host"
_UNKNOWN = "Unknown outbound host"


def probe_client(docker_host: str | None) -> httpx.AsyncClient:
    """A client with the SSRF guard (no loopback, link-local or socket proxy host)."""
    return safe_async_client(TIMEOUT_SECONDS, docker_host)


async def probe(client: httpx.AsyncClient, url: str) -> CheckResult:
    """Send one GET to `url`. The detail is short and has no raw error text."""
    try:
        async with (
            asyncio.timeout(TIMEOUT_SECONDS),
            client.stream("GET", url) as response,
        ):
            status = response.status_code
            cert_end = _cert_end(response)
    except httpx.TimeoutException, TimeoutError:
        return CheckResult(ok=False, detail="Timeout", time=clock.now())
    except httpx.HTTPError as exc:
        return CheckResult(ok=False, detail=_error_detail(exc), time=clock.now())
    except httpx.InvalidURL:
        return CheckResult(ok=False, detail="Request error", time=clock.now())
    return CheckResult(
        ok=200 <= status < 400,
        detail=f"HTTP {status}",
        time=clock.now(),
        cert_end=cert_end,
    )


def _cert_end(response: httpx.Response) -> datetime | None:
    """The end of the certificate of this connection. None: no HTTPS."""
    stream: Any = response.extensions.get("network_stream")
    tls: ssl.SSLObject | None = stream and stream.get_extra_info("ssl_object")
    if tls is None:
        return None
    # The client checks the certificate, so it is there and it has an end.
    cert: Any = tls.getpeercert()
    return datetime.fromtimestamp(ssl.cert_time_to_seconds(cert["notAfter"]), UTC)


def _error_detail(exc: httpx.HTTPError) -> str:
    if not isinstance(exc, httpx.ConnectError):
        return "Request error"
    if _BLOCKED in str(exc):
        return "Blocked address"
    if _UNKNOWN in str(exc):
        return "Host not found"
    cause: BaseException | None = exc
    while cause is not None:
        if isinstance(cause, ssl.SSLError):
            return "TLS error"
        # httpcore does not set the cause, only the context.
        cause = cause.__cause__ or cause.__context__
    return "Connection error"


# Checks one URL. The monitor calls it; tests give a fake.
Probe = Callable[[str], Awaitable[CheckResult]]


def make_probe(docker_host: str | None) -> Probe:
    """A probe with its own client for each check (a few checks each hour)."""

    async def run(url: str) -> CheckResult:
        async with probe_client(docker_host) as client:
            return await probe(client, url)

    return run
