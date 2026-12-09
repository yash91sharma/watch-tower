"""Security headers and CSRF checks on HTTP requests.

A pure ASGI middleware, so that streams (SSE, log download) stay streams.
Radix UI adds <style> elements, so the CSP allows inline styles.
"""

from starlette.datastructures import Headers
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from wt.api.deps import READ_ONLY_METHODS, is_api_path, is_mcp_path
from wt.api.errors import error_response
from wt.net import OriginError, check_request_origin

CSP = (
    b"default-src 'self'; img-src 'self' data:; "
    b"style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; "
    b"base-uri 'none'; form-action 'self'; object-src 'none'"
)
SECURITY_HEADERS = [
    (b"content-security-policy", CSP),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"same-origin"),
    (b"strict-transport-security", b"max-age=31536000"),
]
API_NO_STORE = (b"cache-control", b"no-store, private")
_CSRF_EXEMPT_PATHS = frozenset({"/api/push/send"})
_ALLOWED_FETCH_SITES = frozenset({"same-origin", "none"})


def _csrf_error(scope: Scope) -> Response | None:
    """Reject cross-origin, same-site, and non-JSON mutations on cookie-auth API routes."""
    method = str(scope.get("method", "GET")).upper()
    path = str(scope.get("path", ""))
    if (
        method in READ_ONLY_METHODS
        or not (is_api_path(path) or is_mcp_path(path))
        or path in _CSRF_EXEMPT_PATHS
    ):
        return None
    headers = Headers(scope=scope)
    fetch_site = headers.get("sec-fetch-site")
    if fetch_site is not None and fetch_site.lower() not in _ALLOWED_FETCH_SITES:
        return error_response(403, "Cross-origin request is not allowed")
    origin = headers.get("origin")
    if origin is not None:
        try:
            check_request_origin(origin, headers.get("host"))
        except OriginError:
            return error_response(403, "Cross-origin request is not allowed")
    content_type = headers.get("content-type")
    if content_type is not None:
        media_type = content_type.split(";", 1)[0].strip().lower()
        if media_type != "application/json":
            return error_response(415, "Use Content-Type: application/json")
    return None


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = str(scope.get("path", ""))
        is_api = is_api_path(path) or is_mcp_path(path)

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = [*message.get("headers", []), *SECURITY_HEADERS]
                if is_api and not any(
                    name.lower() == b"cache-control" for name, _ in headers
                ):
                    headers.append(API_NO_STORE)
                message["headers"] = headers
            await send(message)

        blocked = _csrf_error(scope)
        if blocked is not None:
            await blocked(scope, receive, send_with_headers)
            return

        await self.app(scope, receive, send_with_headers)
