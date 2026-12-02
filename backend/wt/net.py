"""Outbound URL validation: strict HTTP(S) parsing, origin checks and SSRF guards.

Watch Tower talks to local home-lab services (for example Ollama), so LAN and Docker
addresses stay allowed. Loopback, link-local (cloud metadata), unspecified, multicast and
the configured Docker socket proxy host are blocked.
"""

import socket
from ipaddress import IPv4Address, IPv6Address, ip_address
from urllib.parse import SplitResult, urlsplit

_DEFAULT_PORTS = {"http": 80, "https": 443}
_DOCKER_TCP_SCHEMES = ("tcp://", "http://", "https://")

IpAddress = IPv4Address | IPv6Address


def parse_http_url(value: str) -> SplitResult | None:
    """Parse an http or https base URL. None if it is invalid or has creds, query or fragment."""
    if any(char.isspace() or ord(char) < 32 for char in value):
        return None
    try:
        parsed = urlsplit(value)
        _ = parsed.port
    except ValueError:
        return None
    if parsed.scheme not in _DEFAULT_PORTS or not parsed.hostname:
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    if parsed.query or parsed.fragment:
        return None
    return parsed


def same_origin(first: str, second: str) -> bool:
    """True if both values are valid HTTP(S) URLs with the same scheme, host and port."""
    left, right = parse_http_url(first), parse_http_url(second)
    if left is None or right is None:
        return False
    return _origin(left) == _origin(right)


def is_safe_outbound_url(url: str, docker_host: str | None = None) -> bool:
    """True if `url` is a valid HTTP(S) URL that does not target a blocked host or IP."""
    parsed = parse_http_url(url)
    if parsed is None or parsed.hostname is None:
        return False
    host = parsed.hostname.rstrip(".").lower()
    if host == "localhost" or host.endswith(".localhost"):
        return False
    docker_name, docker_ips = _docker_host_target(docker_host)
    if docker_name is not None and host == docker_name:
        return False
    return not any(_is_blocked_ip(ip) or ip in docker_ips for ip in _resolve_ips(host))


def _origin(parsed: SplitResult) -> tuple[str, str, int]:
    port = parsed.port or _DEFAULT_PORTS[parsed.scheme]
    assert parsed.hostname is not None  # noqa: S101  (parse_http_url checks this)
    return parsed.scheme, parsed.hostname.lower(), port


def _is_blocked_ip(ip: IpAddress) -> bool:
    if isinstance(ip, IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast


def _resolve_ips(host: str) -> set[IpAddress]:
    try:
        return {ip_address(host)}
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except OSError:
        return set()
    return {ip_address(str(info[4][0])) for info in infos}


def _docker_host_target(
    docker_host: str | None,
) -> tuple[str | None, set[IpAddress]]:
    if not docker_host or not docker_host.startswith(_DOCKER_TCP_SCHEMES):
        return None, set()
    hostname = urlsplit(docker_host).hostname
    if not hostname:
        return None, set()
    name = hostname.rstrip(".").lower()
    return name, _resolve_ips(name)
