"""Tests for the uptime probe in wt.health.probe (httpx mock transport)."""

import asyncio
import socket
import ssl
from collections.abc import Callable

import httpx
import pytest

from wt.clock import FakeClock
from wt.health.probe import make_probe, probe, probe_client

pytestmark = pytest.mark.anyio

URL = "http://web:8080/health"


def client(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.mark.parametrize(
    ("status", "ok"),
    [
        (200, True),
        (204, True),
        (302, True),
        (399, True),
        (401, False),
        (404, False),
        (502, False),
    ],
)
async def test_status_200_to_399_is_up(status: int, ok: bool, clock: FakeClock) -> None:
    async with client(lambda _: httpx.Response(status)) as http:
        result = await probe(http, URL)

    assert (result.ok, result.detail, result.time) == (
        ok,
        f"HTTP {status}",
        clock.now(),
    )


async def test_the_probe_sends_a_get_and_does_not_follow_redirects() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(302, headers={"Location": "http://other/"})

    async with client(handler) as http:
        result = await probe(http, URL)

    assert result.ok is True
    assert [(item.method, str(item.url)) for item in requests] == [("GET", URL)]


def raises(exc: Exception) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        raise exc

    return handler


def tls_error() -> httpx.ConnectError:
    try:
        try:
            raise ssl.SSLCertVerificationError("certificate has expired")
        except ssl.SSLError as cause:
            raise httpx.ConnectError("secret detail") from cause
    except httpx.ConnectError as exc:
        return exc


@pytest.mark.parametrize(
    ("exc", "detail"),
    [
        (httpx.ConnectTimeout("t"), "Timeout"),
        (httpx.ReadTimeout("t"), "Timeout"),
        (tls_error(), "TLS error"),
        (httpx.ConnectError("Blocked outbound host: localhost"), "Blocked address"),
        (httpx.ConnectError("Unknown outbound host: web"), "Host not found"),
        (httpx.ConnectError("refused"), "Connection error"),
        (httpx.RemoteProtocolError("bad"), "Request error"),
    ],
)
async def test_errors_give_a_short_detail(exc: Exception, detail: str) -> None:
    async with client(raises(exc)) as http:
        result = await probe(http, URL)

    assert (result.ok, result.detail) == (False, detail)


async def test_a_url_that_httpx_rejects_is_a_failure() -> None:
    async with client(lambda _: httpx.Response(200)) as http:
        result = await probe(http, "http://exa\x00mple/")

    assert (result.ok, result.detail) == (False, "Request error")


async def test_the_probe_client_blocks_loopback() -> None:
    async with probe_client(docker_host=None) as http:
        result = await probe(http, "http://localhost:1/")

    assert (result.ok, result.detail) == (False, "Blocked address")


async def test_the_probe_client_gives_host_not_found_when_dns_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def no_answer(*args: object, **kwargs: object) -> object:
        raise socket.gaierror("not found")

    monkeypatch.setattr(socket, "getaddrinfo", no_answer)

    async with probe_client(docker_host=None) as http:
        result = await probe(http, "http://typo-app:8080/")

    assert (result.ok, result.detail) == (False, "Host not found")


async def test_make_probe_uses_the_probe_client() -> None:
    result = await make_probe(None)("http://localhost:1/")

    assert (result.ok, result.detail) == (False, "Blocked address")


async def test_the_time_limit_is_for_the_full_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The timeout of httpx starts again with each byte. A slow app must not hold the
    check, because the crash alerts wait for it.
    """

    async def slow(_: httpx.Request) -> httpx.Response:
        await asyncio.Event().wait()
        raise AssertionError

    monkeypatch.setattr("wt.health.probe.TIMEOUT_SECONDS", 0.05)
    transport = httpx.MockTransport(slow)
    async with asyncio.timeout(5), httpx.AsyncClient(transport=transport) as http:
        result = await probe(http, URL)

    assert (result.ok, result.detail) == (False, "Timeout")
