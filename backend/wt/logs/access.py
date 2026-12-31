"""The Traefik access log (pure): read a JSON access line, and find the container of its
backend URL.

Traefik writes the access log as JSON on stdout (`accessLog: {format: json}`). Its own
log lines are on stdout too: an access line is a JSON object with `DownstreamStatus`.
"""

import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast
from urllib.parse import urlsplit


@dataclass(frozen=True)
class AccessLine:
    """One request in the Traefik access log."""

    time: datetime
    # The host of the backend URL (ServiceURL): a container name, alias or IP address.
    host: str
    # The status code that the client got (DownstreamStatus).
    status: int
    duration_ms: float
    method: str
    # The path with no query (the query can contain tokens).
    path: str
    client_ip: str
    router: str
    # The bytes of the request body that the app read (RequestContentSize).
    upload_bytes: int


def _text(data: dict[str, Any], key: str, default: str = "") -> str:
    value = data.get(key)
    return value if isinstance(value, str) else default


def _int(data: dict[str, Any], key: str) -> int | None:
    value = data.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def parse_access_line(text: str, time: datetime) -> AccessLine | None:
    """The request of a Traefik access line, or None for other lines. A request that
    Traefik answered itself (no router, a redirect) has no backend: also None.
    """
    if not text.startswith("{"):
        return None
    try:
        # A JSON text that starts with "{" is an object.
        fields = cast("dict[str, Any]", json.loads(text))
        host = urlsplit(_text(fields, "ServiceURL")).hostname
    except ValueError, RecursionError:
        # Not JSON, too deep for the parser, or a bad URL.
        return None
    status = _int(fields, "DownstreamStatus")
    duration = _int(fields, "Duration")
    if status is None or duration is None or not host:
        return None
    return AccessLine(
        time=time,
        host=host,
        status=status,
        duration_ms=duration / 1_000_000,
        method=_text(fields, "RequestMethod"),
        path=_text(fields, "RequestPath", "/").split("?", 1)[0],
        client_ip=_text(fields, "ClientHost"),
        router=_text(fields, "RouterName"),
        upload_bytes=_int(fields, "RequestContentSize") or 0,
    )


def is_traefik(image: str | None) -> bool:
    """A Traefik container: the image name ends with `traefik` (any registry and tag)."""
    if image is None:
        return False
    name = image.split("@")[0].split("/")[-1].split(":")[0]
    return name.endswith("traefik")


@dataclass(frozen=True)
class ContainerAddresses:
    """The names (the container name and its DNS names on its networks) and the IP
    addresses of a container.
    """

    name: str
    names: frozenset[str]
    ips: frozenset[str]


class AddressBook:
    """Finds the container of a backend host. A container name beats an alias. A host
    that 2 containers share (an alias or an IP address) finds no container.
    """

    def __init__(self, containers: Iterable[ContainerAddresses]) -> None:
        containers = list(containers)
        self._names = {item.name.lower(): item.name for item in containers}
        self._others: dict[str, str | None] = {}
        for item in containers:
            for host in {*item.names, *item.ips}:
                key = host.lower()
                if key in self._names:
                    continue
                known = self._others.get(key, item.name)
                self._others[key] = item.name if known == item.name else None

    def container(self, host: str) -> str | None:
        key = host.lower()
        return self._names.get(key) or self._others.get(key)
