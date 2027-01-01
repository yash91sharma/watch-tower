"""Tests for the uptime probe in wt.health.probe (httpx mock transport)."""

import asyncio
import socket
import ssl
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from wt.clock import FakeClock, now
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


@pytest.mark.parametrize(
    ("exc", "detail"),
    [
        (httpx.ConnectTimeout("t"), "Timeout"),
        (httpx.ReadTimeout("t"), "Timeout"),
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


def make_cert(path: Path, end: datetime) -> Path:
    """A self-signed certificate for localhost, with its key."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(end - timedelta(days=90))
        .not_valid_after(end)
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), False)
        .sign(key, hashes.SHA256())
    )
    path.write_bytes(
        cert.public_bytes(serialization.Encoding.PEM)
        + key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return path


@asynccontextmanager
async def web_server(cert: Path | None) -> AsyncGenerator[str]:
    """A real local server that answers 200, with TLS if `cert` is set. Its URL."""

    async def answer(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        await reader.readuntil(b"\r\n\r\n")
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n")
        await writer.drain()
        writer.close()

    context = None
    if cert is not None:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert)
    async with await asyncio.start_server(
        answer, "127.0.0.1", 0, ssl=context
    ) as server:
        port = server.sockets[0].getsockname()[1]
        yield f"{'http' if cert is None else 'https'}://localhost:{port}/"


async def test_an_https_check_gives_the_end_of_the_certificate(tmp_path: Path) -> None:
    end = now().replace(microsecond=0) + timedelta(days=3)
    cert = make_cert(tmp_path / "cert.pem", end)
    trust = ssl.create_default_context(cafile=cert)

    async with web_server(cert) as url, httpx.AsyncClient(verify=trust) as http:
        result = await probe(http, url)

    assert (result.ok, result.cert_end) == (True, end)


async def test_an_http_check_has_no_certificate() -> None:
    async with web_server(None) as url, httpx.AsyncClient() as http:
        result = await probe(http, url)

    assert (result.ok, result.cert_end) == (True, None)


async def test_an_expired_certificate_is_a_tls_error(tmp_path: Path) -> None:
    """With a real server: httpx does not set the TLS error as the direct cause."""
    cert = make_cert(tmp_path / "cert.pem", now() - timedelta(days=1))
    trust = ssl.create_default_context(cafile=cert)

    async with web_server(cert) as url, httpx.AsyncClient(verify=trust) as http:
        result = await probe(http, url)

    assert (result.ok, result.detail, result.cert_end) == (False, "TLS error", None)
