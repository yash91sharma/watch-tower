"""Tests for the browser cookie and Bearer token helpers in wt.api.deps."""

from fastapi import Response

from wt.api.deps import (
    bearer_token,
    clear_browser_cookie,
    clear_legacy_cookie,
    set_browser_cookie,
)


def test_browser_cookie_flags_have_no_max_age() -> None:
    response = Response()

    set_browser_cookie(response, "tok")

    cookie = response.headers["set-cookie"]
    assert cookie.startswith("wt_browser=tok;")
    assert "HttpOnly" in cookie
    assert "Secure" in cookie
    assert "SameSite=strict" in cookie
    assert "Path=/" in cookie
    assert "Max-Age" not in cookie
    assert "expires" not in cookie.lower()


def test_clear_browser_and_legacy_cookies() -> None:
    response = Response()

    clear_browser_cookie(response)
    clear_legacy_cookie(response)

    cookies = response.headers.getlist("set-cookie")
    assert [cookie.split(";", 1)[0] for cookie in cookies] == [
        'wt_browser=""',
        'wt_session=""',
    ]
    # The browser deletes a cookie only if the attributes match the set cookie.
    for cookie in cookies:
        assert "Max-Age=0" in cookie
        assert "HttpOnly" in cookie
        assert "Secure" in cookie
        assert "SameSite=strict" in cookie
        assert "Path=/;" in cookie or cookie.endswith("Path=/")


def test_bearer_token_parsing() -> None:
    assert bearer_token("Bearer abc123") == "abc123"
    assert bearer_token("bearer   abc123  ") == "abc123"
    assert bearer_token(None) is None
    assert bearer_token("") is None
    assert bearer_token("Basic abc123") is None
    assert bearer_token("Bearer ") is None
    assert bearer_token("Bearer a b") is None
