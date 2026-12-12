"""/api/mcp-tokens: list, create, update, and revoke named MCP Bearer tokens."""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict

from wt.api.deps import Ctx, LabelStr, ResourceId, require_recent_auth
from wt.auth.mcp_tokens import (
    McpTokenLimitError,
    create_mcp_token,
    delete_mcp_token,
    list_mcp_tokens,
    update_mcp_token,
)

router = APIRouter(prefix="/mcp-tokens", tags=["mcp-tokens"])

MCP_ENDPOINT_PATH = "/mcp"


class McpTokenCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    label: LabelStr
    allow_logs: bool = False


class McpTokenUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    allow_logs: bool


class McpTokenOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    label: str
    token_prefix: str
    allow_logs: bool
    created: datetime
    last_used: datetime | None


class McpTokensOut(BaseModel):
    endpoint_path: str
    tokens: list[McpTokenOut]


class McpTokenCreatedOut(BaseModel):
    token: McpTokenOut
    secret: str


@router.get("")
def get_mcp_tokens(ctx: Ctx) -> McpTokensOut:
    """List saved MCP tokens, oldest first, with the MCP endpoint path."""
    items = list_mcp_tokens(ctx.engine)
    return McpTokensOut(
        endpoint_path=MCP_ENDPOINT_PATH,
        tokens=[McpTokenOut.model_validate(item) for item in items],
    )


@router.post("", status_code=201, dependencies=[Depends(require_recent_auth)])
def add_mcp_token(body: McpTokenCreateIn, ctx: Ctx) -> McpTokenCreatedOut:
    """Create one MCP token and return its secret one time."""
    try:
        item, secret = create_mcp_token(
            ctx.engine, body.label, allow_logs=body.allow_logs
        )
    except McpTokenLimitError as error:
        raise HTTPException(409, str(error)) from None
    return McpTokenCreatedOut(token=McpTokenOut.model_validate(item), secret=secret)


@router.patch("/{token_id}", dependencies=[Depends(require_recent_auth)])
def patch_mcp_token(
    token_id: ResourceId, body: McpTokenUpdateIn, ctx: Ctx
) -> McpTokenOut:
    """Update the per-token log access flag."""
    item = update_mcp_token(ctx.engine, token_id, allow_logs=body.allow_logs)
    if item is None:
        raise HTTPException(404, "MCP token not found")
    return McpTokenOut.model_validate(item)


@router.delete("/{token_id}", status_code=204)
def remove_mcp_token(token_id: ResourceId, ctx: Ctx) -> None:
    """Revoke one MCP token immediately."""
    if not delete_mcp_token(ctx.engine, token_id):
        raise HTTPException(404, "MCP token not found")
