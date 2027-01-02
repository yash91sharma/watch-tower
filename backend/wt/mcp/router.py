"""Stateless Streamable HTTP router for `/mcp`."""

import asyncio
import json
import logging
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as package_version

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from wt import clock
from wt.api.deps import Ctx, bearer_token
from wt.api.errors import stop_if_limited
from wt.auth.mcp_tokens import McpTokenItem, authenticate_mcp_token
from wt.context import AppContext
from wt.mcp.protocol import (
    DEFAULT_PROTOCOL_VERSION,
    PARSE_ERROR,
    SUPPORTED_VERSIONS,
    dispatch,
    jsonrpc_error,
)
from wt.mcp.tools import MCP_TOOLS

log = logging.getLogger(__name__)

router = APIRouter(include_in_schema=False)

MAX_BODY_BYTES = 65_536
_WWW_AUTH = {"WWW-Authenticate": 'Bearer realm="Watch Tower MCP"'}


def _server_version() -> str:
    try:
        return package_version("wt")
    except PackageNotFoundError:  # pragma: no cover
        return "0.0.0"


SERVER_VERSION = _server_version()


async def _require_mcp_token(request: Request, ctx: AppContext) -> McpTokenItem:
    token = bearer_token(request.headers.get("authorization"))
    item = (
        await asyncio.to_thread(authenticate_mcp_token, ctx.engine, token)
        if token is not None
        else None
    )
    if item is None:
        # The limit is only for wrong tokens. Nobody can guess a token of 256 bits, so a
        # visitor with no token must not block the correct one.
        stop_if_limited(ctx.mcp_limit.retry_after())
        ctx.mcp_limit.failure()
        raise HTTPException(401, "Invalid or missing MCP token", headers=_WWW_AUTH)
    ctx.mcp_limit.success()
    return item


async def _read_bounded_body(request: Request) -> bytes:
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_BODY_BYTES:
            raise HTTPException(413, "MCP request body is too large")
        chunks.append(chunk)
    return b"".join(chunks)


@router.post("/mcp")
async def mcp_post(request: Request, ctx: Ctx) -> Response:
    """Handle one stateless MCP JSON-RPC 2.0 request or notification."""
    started = clock.now()
    token = await _require_mcp_token(request, ctx)
    stop_if_limited(ctx.mcp_call_limit.take())

    header_version = request.headers.get("mcp-protocol-version")
    if header_version is not None and header_version not in SUPPORTED_VERSIONS:
        raise HTTPException(400, f"Unsupported MCP-Protocol-Version: {header_version}")

    raw = await _read_bounded_body(request)
    try:
        payload = json.loads(raw)
    except ValueError, RecursionError:
        # Not JSON, or too deep for the parser.
        log.info(
            "MCP token=%s method=parse tool=- status=parse_error ms=0",
            token.token_prefix,
        )
        return JSONResponse(
            jsonrpc_error(None, PARSE_ERROR, "Parse error"),
            status_code=200,
            headers={
                "MCP-Protocol-Version": header_version or DEFAULT_PROTOCOL_VERSION
            },
        )

    result = await dispatch(
        payload,
        ctx=ctx,
        allow_logs=token.allow_logs,
        tools=MCP_TOOLS,
        server_version=SERVER_VERSION,
        header_version=header_version,
    )
    elapsed_ms = max(0, int((clock.now() - started).total_seconds() * 1000))
    log.info(
        "MCP token=%s method=%s tool=%s status=%s ms=%d",
        token.token_prefix,
        result.method,
        result.tool_name or "-",
        result.status,
        elapsed_ms,
    )
    headers = {"MCP-Protocol-Version": result.protocol_version}
    if result.response is None:
        return Response(status_code=202, headers=headers)
    return JSONResponse(result.response, status_code=200, headers=headers)


@router.get("/mcp")
@router.delete("/mcp")
async def mcp_method_not_allowed(request: Request, ctx: Ctx) -> Response:
    """Stateless Streamable HTTP does not expose GET SSE or DELETE sessions."""
    await _require_mcp_token(request, ctx)
    return Response(status_code=405, headers={"Allow": "POST"})
