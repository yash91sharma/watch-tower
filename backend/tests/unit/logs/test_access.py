"""Unit tests for the Traefik access log lines and the match to a container."""

import json
from datetime import UTC, datetime

import pytest

from wt.logs.access import (
    AccessLine,
    AddressBook,
    ContainerAddresses,
    is_traefik,
    parse_access_line,
)

TIME = datetime(2026, 12, 23, 7, 0, tzinfo=UTC)


def access_json(**fields: object) -> str:
    data: dict[str, object] = {
        "ClientHost": "192.168.1.20",
        "DownstreamStatus": 200,
        "Duration": 12_500_000,
        "OriginStatus": 200,
        "RequestContentSize": 0,
        "RequestMethod": "GET",
        "RequestPath": "/api/ping?token=abc",
        "RouterName": "photos@docker",
        "ServiceURL": "http://photos-server:2283",
        "level": "info",
    }
    data.update(fields)
    return json.dumps({key: value for key, value in data.items() if value is not None})


def test_parse_an_access_line() -> None:
    line = parse_access_line(access_json(), TIME)

    assert line == AccessLine(
        time=TIME,
        host="photos-server",
        status=200,
        duration_ms=12.5,
        method="GET",
        path="/api/ping",
        client_ip="192.168.1.20",
        router="photos@docker",
        upload_bytes=0,
    )


@pytest.mark.parametrize(
    "text",
    [
        "time=1 level=info msg=started",
        '{"level": "info", "msg": "Configuration loaded"}',
        "{not json",
        "[1]",
        # Traefik made the response itself (no router or a redirect): no backend.
        access_json(ServiceURL=None),
        access_json(ServiceURL="not a url"),
        access_json(DownstreamStatus="200"),
        access_json(Duration=None),
    ],
)
def test_other_lines_are_not_access_lines(text: str) -> None:
    assert parse_access_line(text, TIME) is None


@pytest.mark.parametrize(
    ("size", "upload_bytes"), [(4_200_000, 4_200_000), (None, 0), ("12", 0)]
)
def test_the_size_of_an_upload(size: object, upload_bytes: int) -> None:
    line = parse_access_line(access_json(RequestContentSize=size), TIME)

    assert line is not None
    assert line.upload_bytes == upload_bytes


def test_a_line_with_no_path_or_client() -> None:
    line = parse_access_line(
        access_json(RequestPath=None, ClientHost=None, RequestMethod=None), TIME
    )

    assert line is not None
    assert (line.path, line.client_ip, line.method) == ("/", "", "")


@pytest.mark.parametrize(
    ("image", "expected"),
    [
        ("traefik", True),
        ("traefik:v3.1.2", True),
        ("localhost:5000/traefik@sha256:abc", True),
        ("traefik/whoami:latest", False),
        ("library/traefik", True),
        ("ghcr.io/me/my-traefik", True),
        ("traefik/whoami", False),
        ("nginx", False),
        (None, False),
    ],
)
def test_is_traefik(image: str | None, expected: bool) -> None:
    assert is_traefik(image) is expected


def test_the_address_book_finds_a_container_by_name_alias_or_ip() -> None:
    book = AddressBook(
        [
            ContainerAddresses(
                "photos-server",
                frozenset({"photos-server", "immich"}),
                frozenset({"172.18.0.5"}),
            ),
            ContainerAddresses(
                "db", frozenset({"db", "postgres"}), frozenset({"172.18.0.6"})
            ),
        ]
    )

    assert book.container("photos-server") == "photos-server"
    assert book.container("immich") == "photos-server"
    assert book.container("IMMICH") == "photos-server"
    assert book.container("172.18.0.6") == "db"
    assert book.container("unknown") is None


def test_a_name_beats_an_alias_and_a_shared_alias_finds_no_container() -> None:
    book = AddressBook(
        [
            ContainerAddresses("app", frozenset({"app", "web"}), frozenset()),
            ContainerAddresses("web", frozenset({"web"}), frozenset()),
            ContainerAddresses(
                "a", frozenset({"a", "shared"}), frozenset({"10.0.0.1"})
            ),
            ContainerAddresses(
                "b", frozenset({"b", "shared"}), frozenset({"10.0.0.1"})
            ),
        ]
    )

    assert book.container("web") == "web"
    assert book.container("shared") is None
    assert book.container("10.0.0.1") is None


@pytest.mark.parametrize(
    "line",
    [
        # Too deep for the JSON parser.
        '{"DownstreamStatus": 200, "x": ' + "[" * 100_000 + "]" * 100_000 + "}",
        access_json(ServiceURL="http://[bad"),
    ],
)
def test_an_unusual_line_is_not_an_access_line(line: str) -> None:
    assert parse_access_line(line, TIME) is None
