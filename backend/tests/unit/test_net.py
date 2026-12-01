"""Tests for wt.net: outbound URL safety and origin matching."""

import socket

import pytest

from wt.net import is_safe_outbound_url, same_origin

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
        "http://[::]:8000",
        "http://224.0.0.1",
        "ftp://ntfy.example.com",
        "http://",
        "https://user:pass@ntfy.example.com",
        "https://ntfy.example.com?x=1",
        "https://ntfy.example.com#frag",
        "https://ntfy.example.com:99999",
    ],
)
def test_blocked_urls_fail(url: str) -> None:
    assert is_safe_outbound_url(url) is False


@pytest.mark.parametrize(
    "url",
    [
        "https://ntfy.example.com",
        "http://192.168.1.20:11434",
        "http://10.0.0.5:8080",
        "http://ntfy:80",
        "http://llm:8000",
    ],
)
def test_allowed_urls_pass(url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        fake_resolve({"ntfy": ["172.18.0.4"], "llm": ["172.18.0.5"]}),
    )

    assert is_safe_outbound_url(url) is True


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
                "ntfy": ["172.20.0.3"],
            }
        ),
    )
    docker_host = "tcp://wt-socket-proxy:2375"

    assert is_safe_outbound_url("http://wt-socket-proxy:2375", docker_host) is False
    assert is_safe_outbound_url("http://172.20.0.2:2375", docker_host) is False
    assert is_safe_outbound_url("http://alias.local:2375", docker_host) is False
    assert is_safe_outbound_url("http://ntfy", docker_host) is True


def test_unix_docker_host_does_not_block_http_targets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", fake_resolve({"ntfy": ["172.20.0.3"]}))

    assert is_safe_outbound_url("http://ntfy", "unix:///var/run/docker.sock") is True
    assert is_safe_outbound_url("http://ntfy", "tcp://") is True


def test_same_origin() -> None:
    assert same_origin("https://NTFY.example.com/a", "https://ntfy.example.com:443/b")
    assert same_origin("http://ntfy.local:80", "http://ntfy.local/topic")
    assert not same_origin("https://ntfy.example.com", "http://ntfy.example.com")
    assert not same_origin("https://ntfy.example.com", "https://ntfy.example.com:8443")
    assert not same_origin("https://ntfy.example.com", "https://evil.example.com")
    assert not same_origin("https://ntfy.example.com", "not-a-url")
    assert not same_origin("https://ntfy.example.com:99999", "https://ntfy.example.com")
