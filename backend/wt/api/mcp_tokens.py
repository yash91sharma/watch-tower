"""/api/mcp-tokens: list, create, update, and revoke named MCP Bearer tokens."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path
from pydantic import BaseModel, BeforeValidator, ConfigDict, StringConstraints

from wt.api.deps import Ctx
from wt.auth.mcp_tokens import (
    McpTokenItem,
    McpTokenLimitError,
    create_mcp_token,
    delete_mcp_token,
    list_mcp_tokens,
    update_mcp_token,
)
from wt.notify.messages import strip_text

router = APIRouter(prefix="/mcp-tokens", tags=["mcp-tokens"])

MCP_ENDPOINT_PATH = "/mcp"
TokenLabel = Annotated[
    str, BeforeValidator(strip_text), StringConstraints(min_length=1, max_length=64)
]
TokenId = Annotated[int, Path(ge=1, le=1_000_000_000)]


class McpTokenCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    label: TokenLabel
    allow_logs: bool = False


class McpTokenUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    allow_logs: bool


class McpTokenOut(BaseModel):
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


def _to_out(item: McpTokenItem) -> McpTokenOut:
    return McpTokenOut(
        id=item.id,
        label=item.label,
        token_prefix=item.token_prefix,
        allow_logs=item.allow_logs,
        created=item.created,
        last_used=item.last_used,
    )


@router.get("")
def get_mcp_tokens(ctx: Ctx) -> McpTokensOut:
    """List saved MCP tokens, oldest first, with the MCP endpoint path."""
    items = list_mcp_tokens(ctx.engine)
    return McpTokensOut(
        endpoint_path=MCP_ENDPOINT_PATH,
        tokens=[_to_out(item) for item in items],
    )


@router.post("", status_code=201)
def add_mcp_token(body: McpTokenCreateIn, ctx: Ctx) -> McpTokenCreatedOut:
    """Create one MCP token and return its secret one time."""
    try:
        item, secret = create_mcp_token(
            ctx.engine, body.label, allow_logs=body.allow_logs
        )
    except McpTokenLimitError as error:
        raise HTTPException(409, str(error)) from None
    return McpTokenCreatedOut(token=_to_out(item), secret=secret)


@router.patch("/{token_id}")
def patch_mcp_token(token_id: TokenId, body: McpTokenUpdateIn, ctx: Ctx) -> McpTokenOut:
    """Update the per-token log access flag."""
    item = update_mcp_token(ctx.engine, token_id, allow_logs=body.allow_logs)
    if item is None:
        raise HTTPException(404, "MCP token not found")
    return _to_out(item)


@router.delete("/{token_id}", status_code=204)
def remove_mcp_token(token_id: TokenId, ctx: Ctx) -> None:
    """Revoke one MCP token immediately."""
    if not delete_mcp_token(ctx.engine, token_id):
        raise HTTPException(404, "MCP token not found")
