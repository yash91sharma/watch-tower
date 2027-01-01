"""Outbound URL validation: strict HTTP(S) parsing, origin checks and SSRF guards.

Watch Tower talks to local home-lab services (for example Ollama), so LAN and Docker
addresses stay allowed. Loopback, link-local (cloud metadata), unspecified, multicast and
the configured Docker socket proxy host are blocked.
"""

import asyncio
import re
import socket
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from ipaddress import IPv4Address, IPv4Network, IPv6Address, ip_address
from typing import Literal
from urllib.parse import SplitResult, urlsplit

import httpcore
import httpx

DEFAULT_PORTS = {"http": 80, "https": 443}
_DOCKER_TCP_SCHEMES = frozenset({"tcp", "http", "https"})
_THIS_NETWORK = IPv4Network("0.0.0.0/8")
# DNS lookups have their own threads. When the DNS server does not answer, a lookup takes
# some seconds. In the shared threads, the pages and the DB jobs then wait too. The number
# is large enough for one uptime check of each app at the same time.
_DNS_THREADS = ThreadPoolExecutor(max_workers=100, thread_name_prefix="dns")
_BAD_URL_CHAR = re.compile(r"[\s\x00-\x1f]")

_IpAddress = IPv4Address | IPv6Address
# The last known IPs of each Docker host name. A stopped socket proxy has no DNS name. Then
# WT continues to block these IPs, and it can still send its push messages.
_last_docker_ips: dict[str, set[_IpAddress]] = {}
# Why a host gets no IP: the DNS gives no IP, or the SSRF rules block it.
HostProblem = Literal["not_found", "blocked"]


def parse_http_url(value: str, *, allow_query: bool = False) -> SplitResult | None:
    """Parse an http or https URL. None if it is invalid or has creds, fragment or disallowed query."""
    if not value or _BAD_URL_CHAR.search(value) is not None:
        return None
    try:
        parsed = urlsplit(value)
        _ = parsed.port
    except ValueError:
        return None
    if parsed.scheme not in DEFAULT_PORTS or not parsed.hostname:
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    if parsed.fragment or (not allow_query and parsed.query):
        return None
    return parsed


def format_origin(parsed: SplitResult) -> str:
    """Format `<scheme>://<host>[:<non-default-port>]` from a parsed HTTP(S) URL."""
    assert parsed.hostname is not None  # noqa: S101  (parse_http_url checks this)
    host = parsed.hostname.lower()
    formatted_host = f"[{host}]" if ":" in host else host
    port = parsed.port
    if port is not None and port != DEFAULT_PORTS[parsed.scheme]:
        return f"{parsed.scheme}://{formatted_host}:{port}"
    return f"{parsed.scheme}://{formatted_host}"


def same_origin(first: str, second: str) -> bool:
    """True if both values are valid HTTP(S) URLs with the same scheme, host and port."""
    left, right = parse_http_url(first), parse_http_url(second)
    if left is None or right is None:
        return False
    return _origin(left) == _origin(right)


OriginProblem = Literal["origin", "host", "match"]


class OriginError(ValueError):
    """The Origin header is not valid, the Host header is not valid, or they differ."""

    def __init__(self, reason: OriginProblem) -> None:
        super().__init__(reason)
        self.reason: OriginProblem = reason


def check_request_origin(origin: str | None, host: str | None) -> SplitResult:
    """The parsed `Origin` header if it is a bare HTTP(S) origin that matches `Host`.

    The CSRF check and the passkey check use it. Raises OriginError.
    """
    parsed = parse_http_url(origin or "")
    if parsed is None or parsed.path or parsed.hostname is None:
        raise OriginError("origin")
    host_parsed = parse_http_url(f"{parsed.scheme}://{host or ''}")
    if host_parsed is None or host_parsed.path:
        raise OriginError("host")
    if _origin(parsed) != _origin(host_parsed):
        raise OriginError("match")
    return parsed


def is_safe_outbound_url(
    url: str,
    docker_host: str | None = None,
    *,
    require_dns: bool = True,
) -> bool:
    """True if `url` is a valid HTTP(S) URL that does not target a blocked host or IP."""
    parsed = parse_http_url(url)
    if parsed is None or parsed.hostname is None:
        return False
    result = _check_host(parsed.hostname, docker_host, require_dns=require_dns)
    if result == "not_found":
        return not require_dns
    return result != "blocked"


async def run_in_dns_thread[*Args, T](func: Callable[[*Args], T], *args: *Args) -> T:
    """Run a function that does a DNS lookup, not in the shared threads."""
    return await asyncio.get_running_loop().run_in_executor(_DNS_THREADS, func, *args)


def resolve_safe_ip(
    host: str, docker_host: str | None = None
) -> _IpAddress | HostProblem:
    """Resolve `host` once, verify SSRF rules fail-closed, and return the first safe IP.

    "not_found": the DNS gives no IP for `host`. "blocked": the SSRF rules block it.
    """
    return _check_host(host, docker_host, require_dns=True)


class _SafeNetworkBackend(httpcore.AsyncNetworkBackend):
    """Connects TCP only to a DNS-resolved IP that passes SSRF checks (no rebinding).

    It wraps the default backend of the pool and gives it the checked IP. The timeout is
    for the DNS lookup and the connect together.
    """

    def __init__(
        self, inner: httpcore.AsyncNetworkBackend, docker_host: str | None = None
    ) -> None:
        self._inner = inner
        self._docker_host = docker_host

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        try:
            async with asyncio.timeout(timeout):
                result = await run_in_dns_thread(
                    resolve_safe_ip, host, self._docker_host
                )
                if result == "not_found":
                    raise httpcore.ConnectError(f"Unknown outbound host: {host}")
                if result == "blocked":
                    raise httpcore.ConnectError(f"Blocked outbound host: {host}")
                return await self._inner.connect_tcp(
                    str(result),
                    port,
                    timeout=timeout,
                    local_address=local_address,
                    socket_options=socket_options,
                )
        except TimeoutError:
            raise httpcore.ConnectTimeout(f"No connection in time: {host}") from None

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


def safe_async_transport(
    docker_host: str | None = None,
) -> httpx.AsyncHTTPTransport:
    """Async HTTP transport that checks SSRF rules and dials the pinned IP.

    httpx has no public way to set the network backend, so this sets the private
    attribute. test_a_request_through_the_safe_transport_is_blocked fails if it changes.
    """
    transport = httpx.AsyncHTTPTransport()
    pool = transport._pool  # pyright: ignore[reportPrivateUsage]
    pool._network_backend = _SafeNetworkBackend(pool._network_backend, docker_host)  # pyright: ignore[reportPrivateUsage]
    return transport


def safe_async_client(
    timeout: float, docker_host: str | None = None
) -> httpx.AsyncClient:
    """Async HTTP client with no redirects, no proxy from env, and the SSRF guard."""
    return httpx.AsyncClient(
        timeout=timeout,
        follow_redirects=False,
        trust_env=False,
        transport=safe_async_transport(docker_host),
    )


def _origin(parsed: SplitResult) -> tuple[str, str, int]:
    port = parsed.port or DEFAULT_PORTS[parsed.scheme]
    assert parsed.hostname is not None  # noqa: S101  (parse_http_url checks this)
    return parsed.scheme, parsed.hostname.lower(), port


def _canonical_ip(ip: _IpAddress) -> _IpAddress:
    if isinstance(ip, IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _is_blocked_ip(ip: _IpAddress) -> bool:
    return (
        ip.is_loopback
        or ip.is_link_local
        or ip.is_unspecified
        or ip.is_multicast
        or (isinstance(ip, IPv4Address) and ip in _THIS_NETWORK)
    )


def _resolve_ips(host: str) -> list[_IpAddress]:
    try:
        return [_canonical_ip(ip_address(host))]
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except OSError, UnicodeError:
        # UnicodeError: a name that DNS cannot encode (an empty or too long label).
        return []
    return list(
        dict.fromkeys(_canonical_ip(ip_address(str(info[4][0]))) for info in infos)
    )


def _docker_host_name(docker_host: str | None) -> str | None:
    if not docker_host:
        return None
    parsed = urlsplit(docker_host)
    if parsed.scheme not in _DOCKER_TCP_SCHEMES or not parsed.hostname:
        return None
    return parsed.hostname.rstrip(".").lower()


def learn_docker_ips(docker_host: str | None) -> None:
    """Keep the IPs of the Docker host. The Docker client calls it after each connect."""
    name = _docker_host_name(docker_host)
    if name is not None:
        _docker_ips(name)


def _docker_ips(name: str) -> set[_IpAddress]:
    """The IPs of the Docker host, or the last known ones if it does not resolve."""
    ips = set(_resolve_ips(name))
    if ips:
        _last_docker_ips[name] = ips
    return ips or _last_docker_ips.get(name, set())


def _check_host(
    raw_host: str, docker_host: str | None, *, require_dns: bool
) -> _IpAddress | HostProblem:
    """The first safe IP of the host, or the problem.

    `require_dns`: WT must know the IPs of the Docker host, so that it can compare them.
    """
    host = raw_host.rstrip(".").lower()
    if not host or host == "localhost" or host.endswith(".localhost"):
        return "blocked"
    docker_name = _docker_host_name(docker_host)
    if docker_name is not None and host == docker_name:
        return "blocked"
    ips = _resolve_ips(host)
    if not ips:
        return "not_found"
    if any(_is_blocked_ip(ip) for ip in ips):
        return "blocked"
    if docker_name is not None:
        docker_ips = _docker_ips(docker_name)
        if (require_dns and not docker_ips) or any(ip in docker_ips for ip in ips):
            return "blocked"
    return ips[0]
