"""Tests for wt.net: outbound URL safety and origin matching."""

import asyncio
import socket
import threading
from collections.abc import Iterator
from ipaddress import IPv4Address

import httpcore
import httpx
import pytest

from wt import clock
from wt.net import (
    OriginError,
    _SafeNetworkBackend,  # pyright: ignore[reportPrivateUsage]
    check_request_origin,
    format_origin,
    is_safe_outbound_url,
    learn_docker_ips,
    parse_http_url,
    resolve_safe_ip,
    safe_async_transport,
    same_origin,
)

AddrInfo = list[tuple[int, int, int, str, tuple[str, int]]]


def fake_resolve(mapping: dict[str, list[str]]):
    def resolve(host: str, port: object, *args: object, **kwargs: object) -> AddrInfo:
        if host not in mapping:
            raise socket.gaierror("not found")
        return [
            (
                socket.AF_INET6 if ":" in ip else socket.AF_INET,
                socket.SOCK_STREAM,
                0,
                "",
                (ip, 0),
            )
            for ip in mapping[host]
        ]

    return resolve


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8080",
        "http://127.0.0.2",
        "http://[::1]:8080",
        "http://[::ffff:127.0.0.1]:8080",
        "http://localhost:8080",
        "http://sub.localhost:8080",
        "http://LOCALHOST.",
        "http://169.254.169.254/latest/meta-data",
        "http://[fe80::1]:8080",
        "http://0.0.0.0:8000",
        "http://0.0.0.1:8000",
        "http://[::]:8000",
        "http://224.0.0.1",
        "ftp://push.example.com",
        "http://",
        "https://user:pass@push.example.com",
        "https://push.example.com?x=1",
        "https://push.example.com#frag",
        "https://push.example.com:99999",
    ],
)
def test_blocked_urls_fail(url: str) -> None:
    assert is_safe_outbound_url(url) is False


@pytest.mark.parametrize(
    "url",
    [
        "https://push.example.com",
        "http://192.168.1.20:11434",
        "http://10.0.0.5:8080",
        "http://ollama:11434",
        "http://llm:8000",
    ],
)
def test_allowed_urls_pass(url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        fake_resolve(
            {
                "push.example.com": ["93.184.216.34"],
                "ollama": ["172.18.0.4"],
                "llm": ["172.18.0.5"],
            }
        ),
    )

    assert is_safe_outbound_url(url) is True


def test_dns_failure_fails_closed_unless_optional(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", fake_resolve({}))

    assert is_safe_outbound_url("https://missing.example") is False
    assert is_safe_outbound_url("https://missing.example", require_dns=False) is True
    assert (
        is_safe_outbound_url("http://192.168.1.20", "tcp://missing-proxy:2375") is False
    )
    assert (
        is_safe_outbound_url(
            "http://192.168.1.20", "tcp://missing-proxy:2375", require_dns=False
        )
        is True
    )


def test_dns_to_blocked_ip_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        fake_resolve(
            {
                "rebind.example": ["127.0.0.1"],
                "meta.example": ["169.254.169.254"],
                "v6loop.example": ["::ffff:127.0.0.1"],
            }
        ),
    )

    assert is_safe_outbound_url("https://rebind.example") is False
    assert is_safe_outbound_url("https://meta.example") is False
    assert is_safe_outbound_url("https://v6loop.example") is False


def test_docker_host_name_and_ip_are_blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        fake_resolve(
            {
                "wt-socket-proxy": ["172.20.0.2"],
                "alias.local": ["172.20.0.2"],
                "ollama": ["172.20.0.3"],
            }
        ),
    )
    docker_host = "tcp://wt-socket-proxy:2375"

    assert is_safe_outbound_url("http://wt-socket-proxy:2375", docker_host) is False
    assert is_safe_outbound_url("http://172.20.0.2:2375", docker_host) is False
    assert is_safe_outbound_url("http://[::ffff:172.20.0.2]:2375", docker_host) is False
    assert is_safe_outbound_url("http://alias.local:2375", docker_host) is False
    assert (
        is_safe_outbound_url("http://172.20.0.2:2375", "TCP://wt-socket-proxy:2375")
        is False
    )
    assert is_safe_outbound_url("http://ollama", docker_host) is True


def test_resolve_safe_ip_and_transport_pin_checked_ip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        fake_resolve({"ollama": ["172.18.0.4"], "wt-socket-proxy": ["172.20.0.2"]}),
    )

    assert resolve_safe_ip("ollama", "tcp://wt-socket-proxy:2375") == IPv4Address(
        "172.18.0.4"
    )
    assert resolve_safe_ip("", None) == "blocked"
    assert resolve_safe_ip("localhost", None) == "blocked"
    assert resolve_safe_ip("wt-socket-proxy", "tcp://wt-socket-proxy:2375") == "blocked"
    assert resolve_safe_ip("missing.example", None) == "not_found"
    assert (
        resolve_safe_ip("::ffff:172.20.0.2", "tcp://wt-socket-proxy:2375") == "blocked"
    )


@pytest.mark.anyio
async def test_safe_network_backend_dials_pinned_ip_and_blocks_unsafe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        fake_resolve({"ollama": ["172.18.0.4"], "rebind.example": ["127.0.0.1"]}),
    )
    dialed: list[tuple[str, int]] = []

    async def fake_connect_tcp(
        self: object, host: str, port: int, **kwargs: object
    ) -> object:
        dialed.append((host, port))
        return object()

    monkeypatch.setattr(httpcore.AnyIOBackend, "connect_tcp", fake_connect_tcp)
    transport = safe_async_transport("tcp://172.20.0.2:2375")
    backend = transport._pool._network_backend  # pyright: ignore[reportPrivateUsage]
    assert isinstance(backend, _SafeNetworkBackend)

    await backend.connect_tcp("ollama", 11434)
    assert dialed == [("172.18.0.4", 11434)]

    with pytest.raises(httpcore.ConnectError, match="Blocked outbound host"):
        await backend.connect_tcp("rebind.example", 80)
    with pytest.raises(httpcore.ConnectError, match="Unknown outbound host"):
        await backend.connect_tcp("missing.example", 80)


@pytest.fixture
def dead_dns(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A DNS server that does not answer for ".lan". The other names resolve at once."""
    stop = threading.Event()
    resolve = fake_resolve({"ollama": ["172.18.0.4"]})

    def getaddrinfo(host: str, port: object, **kwargs: object) -> AddrInfo:
        if host.endswith(".lan"):
            stop.wait(10)
        return resolve(host, port)

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    yield
    stop.set()


class _Dialed(httpcore.AsyncNetworkBackend):
    """The connect ends with an error that shows the IP."""

    async def connect_tcp(
        self, host: str, *args: object, **kwargs: object
    ) -> httpcore.AsyncNetworkStream:
        raise httpcore.ConnectError(f"dialed {host}")


@pytest.mark.anyio
async def test_slow_dns_lookups_do_not_hold_up_other_work(dead_dns: None) -> None:
    """The pages and the DB jobs use the shared threads (asyncio.to_thread, max 32)."""
    backend = _SafeNetworkBackend(_Dialed())
    lookups = [
        asyncio.create_task(backend.connect_tcp(f"app{index}.lan", 80, timeout=5))
        for index in range(40)
    ]
    await clock.sleep(0)

    await asyncio.wait_for(asyncio.to_thread(threading.get_ident), 2)
    # Another lookup does not wait either.
    with pytest.raises(httpcore.ConnectError, match="dialed 172.18.0.4"):
        await asyncio.wait_for(backend.connect_tcp("ollama", 80, timeout=5), 2)

    for task in lookups:
        task.cancel()
    await asyncio.gather(*lookups, return_exceptions=True)


@pytest.mark.anyio
async def test_the_connect_timeout_includes_the_dns_lookup(dead_dns: None) -> None:
    backend = _SafeNetworkBackend(_Dialed())

    with pytest.raises(httpcore.ConnectTimeout):
        await asyncio.wait_for(backend.connect_tcp("app.lan", 80, timeout=0.05), 2)


def test_unix_docker_host_does_not_block_http_targets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", fake_resolve({"ollama": ["172.20.0.3"]}))

    assert is_safe_outbound_url("http://ollama", "unix:///var/run/docker.sock") is True
    assert is_safe_outbound_url("http://ollama", "tcp://") is True


def test_same_origin() -> None:
    assert same_origin("https://PUSH.example.com/a", "https://push.example.com:443/b")
    assert same_origin("http://push.local:80", "http://push.local/send")
    assert not same_origin("https://push.example.com", "http://push.example.com")
    assert not same_origin("https://push.example.com", "https://push.example.com:8443")
    assert not same_origin("https://push.example.com", "https://evil.example.com")
    assert not same_origin("https://push.example.com", "not-a-url")
    assert not same_origin("https://push.example.com:99999", "https://push.example.com")


@pytest.mark.anyio
async def test_a_request_through_the_safe_transport_is_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The transport sets a private httpcore attribute. If httpcore renames it, the
    guard does nothing: the request then gets "connection refused" and this test fails."""
    monkeypatch.setattr(
        socket, "getaddrinfo", fake_resolve({"rebind.example": ["127.0.0.1"]})
    )

    async with httpx.AsyncClient(transport=safe_async_transport()) as client:
        with pytest.raises(httpx.ConnectError, match="Blocked outbound host"):
            await client.get("http://rebind.example:9/")


@pytest.mark.anyio
async def test_safe_network_backend_sleeps_with_the_inner_backend() -> None:
    slept: list[float] = []

    class Inner(httpcore.AsyncNetworkBackend):
        async def sleep(self, seconds: float) -> None:
            slept.append(seconds)

    await _SafeNetworkBackend(Inner()).sleep(0.5)

    assert slept == [0.5]


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost",
        "http://LOCALHOST.",
        "http://app.localhost",
        "http://app.LOCALHOST",
    ],
)
def test_localhost_names_are_blocked_by_name(
    url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also when the DNS gives a public IP for the name."""
    names = ["localhost", "localhost.", "LOCALHOST.", "app.localhost", "app.LOCALHOST"]
    monkeypatch.setattr(
        socket, "getaddrinfo", fake_resolve({name: ["93.184.216.34"] for name in names})
    )

    assert is_safe_outbound_url(url, require_dns=False) is False


def test_resolve_safe_ip_fails_closed_when_the_docker_host_does_not_resolve(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", fake_resolve({}))

    assert resolve_safe_ip("10.0.0.5", "tcp://missing-proxy:2375") == "blocked"


def test_a_stopped_docker_host_keeps_its_last_known_ips_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stopped socket proxy has no DNS name. WT must still send the push messages, and
    the last known IP of the proxy stays blocked.
    """
    docker_host = "tcp://proxy-that-stops:2375"
    monkeypatch.setattr(
        socket, "getaddrinfo", fake_resolve({"proxy-that-stops": ["172.20.0.2"]})
    )
    learn_docker_ips(docker_host)

    monkeypatch.setattr(socket, "getaddrinfo", fake_resolve({"alias": ["172.20.0.2"]}))

    assert resolve_safe_ip("10.0.0.5", docker_host) == IPv4Address("10.0.0.5")
    assert resolve_safe_ip("172.20.0.2", docker_host) == "blocked"
    assert resolve_safe_ip("alias", docker_host) == "blocked"
    assert resolve_safe_ip("proxy-that-stops", docker_host) == "blocked"


def test_the_docker_host_gets_its_new_ips(monkeypatch: pytest.MonkeyPatch) -> None:
    docker_host = "tcp://proxy-that-moves:2375"
    for ip in ("172.20.0.2", "172.20.0.9"):
        monkeypatch.setattr(
            socket, "getaddrinfo", fake_resolve({"proxy-that-moves": [ip]})
        )
        learn_docker_ips(docker_host)

    assert resolve_safe_ip("172.20.0.9", docker_host) == "blocked"
    assert resolve_safe_ip("172.20.0.2", docker_host) == IPv4Address("172.20.0.2")


def test_a_docker_socket_has_no_ips_to_learn(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", fake_resolve({}))

    learn_docker_ips(None)
    learn_docker_ips("unix:///var/run/docker.sock")

    assert resolve_safe_ip("10.0.0.5", None) == IPv4Address("10.0.0.5")


def test_parse_http_url_allows_a_query_only_when_asked() -> None:
    assert parse_http_url("https://push.example.com/send?x=1") is None
    assert parse_http_url("https://push.example.com/send?x=1", allow_query=True)


@pytest.mark.anyio
async def test_a_request_through_the_safe_transport_to_the_docker_host_is_blocked() -> (
    None
):
    async with httpx.AsyncClient(
        transport=safe_async_transport("tcp://172.20.0.2:2375")
    ) as client:
        with pytest.raises(httpx.ConnectError, match="Blocked outbound host"):
            await client.get("http://172.20.0.2:2375/")


@pytest.mark.anyio
async def test_safe_network_backend_gives_the_options_to_the_inner_backend() -> None:
    calls: list[tuple[str, int, float | None, str | None, object]] = []
    option = (socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)

    class Inner(httpcore.AsyncNetworkBackend):
        async def connect_tcp(
            self,
            host: str,
            port: int,
            timeout: float | None = None,
            local_address: str | None = None,
            socket_options: object = None,
        ) -> httpcore.AsyncNetworkStream:
            calls.append((host, port, timeout, local_address, socket_options))
            raise httpcore.ConnectError("stop")

    with pytest.raises(httpcore.ConnectError, match="stop"):
        await _SafeNetworkBackend(Inner()).connect_tcp(
            "10.0.0.5", 80, timeout=3, local_address="10.0.0.1", socket_options=[option]
        )

    assert calls == [("10.0.0.5", 80, 3, "10.0.0.1", [option])]


@pytest.mark.parametrize(
    ("origin", "host", "expected"),
    [
        ("https://wt.example.com", "wt.example.com", "https://wt.example.com"),
        ("https://WT.example.com", "wt.example.com:443", "https://wt.example.com"),
        ("https://wt:8443", "wt:8443", "https://wt:8443"),
        ("http://localhost:5173", "localhost:5173", "http://localhost:5173"),
    ],
)
def test_check_request_origin_accepts_an_origin_that_matches_the_host(
    origin: str, host: str, expected: str
) -> None:
    assert format_origin(check_request_origin(origin, host)) == expected


@pytest.mark.parametrize(
    ("origin", "host", "reason"),
    [
        (None, "wt", "origin"),
        ("", "wt", "origin"),
        ("null", "wt", "origin"),
        ("https://wt/path", "wt", "origin"),
        ("https://wt", None, "host"),
        ("https://wt", "", "host"),
        ("https://wt", "bad host", "host"),
        ("https://wt", "wt/path", "host"),
        ("https://evil.example.com", "wt", "match"),
        ("https://wt:8443", "wt", "match"),
    ],
)
def test_check_request_origin_gives_the_reason_of_a_failure(
    origin: str | None, host: str | None, reason: str
) -> None:
    with pytest.raises(OriginError) as caught:
        check_request_origin(origin, host)

    assert caught.value.reason == reason


@pytest.mark.parametrize("host", ["app..local", "a" * 64 + ".local"])
def test_a_host_that_dns_cannot_encode_fails_closed(host: str) -> None:
    # getaddrinfo raises UnicodeError (not OSError) before it sends a DNS query.
    assert is_safe_outbound_url(f"http://{host}/health") is False
    assert is_safe_outbound_url(f"http://{host}/health", require_dns=False) is True
