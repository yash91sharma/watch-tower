"""Unit tests for the stateless JSON-RPC 2.0 MCP protocol dispatcher."""

from typing import Any

import pytest
from pydantic import BaseModel, ConfigDict

from wt.mcp.protocol import (
    DEFAULT_PROTOCOL_VERSION,
    READ_ONLY_ANNOTATIONS,
    ToolDef,
    ToolError,
    dispatch,
    negotiate_version,
)


class _EchoIn(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str


class _EmptyIn(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


async def _echo(_ctx: Any, args: BaseModel) -> dict[str, Any]:
    assert isinstance(args, _EchoIn)
    if args.name == "missing":
        raise ToolError("No container 'missing'. Call list_containers.")
    if args.name == "boom":
        raise RuntimeError("sensitive internal detail")
    return {"echo": args.name}


async def _logs(_ctx: Any, _args: BaseModel) -> dict[str, Any]:
    return {"lines": ["ok"]}


TOOLS = (
    ToolDef(
        name="echo",
        title="Echo",
        description="Echo a container name.",
        input_model=_EchoIn,
        requires_logs=False,
        handler=_echo,
    ),
    ToolDef(
        name="get_container_logs",
        title="Container Logs",
        description="Read recent logs.",
        input_model=_EmptyIn,
        requires_logs=True,
        handler=_logs,
    ),
)


def test_negotiate_version() -> None:
    assert negotiate_version("2025-03-26") == "2025-03-26"
    assert negotiate_version("2025-11-25") == "2025-11-25"
    assert negotiate_version("2099-01-01") == DEFAULT_PROTOCOL_VERSION
    assert negotiate_version(None) == DEFAULT_PROTOCOL_VERSION


@pytest.mark.anyio
async def test_initialize_ping_and_notifications() -> None:
    init = await dispatch(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-06-18"},
        },
        ctx=None,
        allow_logs=False,
        tools=TOOLS,
        server_version="0.9.1",
    )
    assert init.response is not None
    assert init.protocol_version == "2025-06-18"
    assert init.response["result"]["protocolVersion"] == "2025-06-18"
    assert init.response["result"]["serverInfo"]["name"] == "watch-tower"

    notif = await dispatch(
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        ctx=None,
        allow_logs=False,
        tools=TOOLS,
        server_version="0.9.1",
    )
    assert notif.response is None
    assert notif.status == "accepted"

    ping = await dispatch(
        {"jsonrpc": "2.0", "id": "p1", "method": "ping"},
        ctx=None,
        allow_logs=False,
        tools=TOOLS,
        server_version="0.9.1",
    )
    assert ping.response == {"jsonrpc": "2.0", "id": "p1", "result": {}}


@pytest.mark.anyio
async def test_tools_list_and_call_enforce_allow_logs_and_errors() -> None:
    listed_no_logs = await dispatch(
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        ctx=None,
        allow_logs=False,
        tools=TOOLS,
        server_version="0.9.1",
    )
    assert listed_no_logs.response is not None
    tools_no_logs = listed_no_logs.response["result"]["tools"]
    assert [t["name"] for t in tools_no_logs] == ["echo"]
    assert tools_no_logs[0]["annotations"] == READ_ONLY_ANNOTATIONS
    assert tools_no_logs[0]["inputSchema"]["additionalProperties"] is False

    listed_with_logs = await dispatch(
        {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
        ctx=None,
        allow_logs=True,
        tools=TOOLS,
        server_version="0.9.1",
    )
    assert listed_with_logs.response is not None
    assert [t["name"] for t in listed_with_logs.response["result"]["tools"]] == [
        "echo",
        "get_container_logs",
    ]

    ok = await dispatch(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "echo", "arguments": {"name": "nginx"}},
        },
        ctx=None,
        allow_logs=False,
        tools=TOOLS,
        server_version="0.9.1",
    )
    assert ok.response is not None
    assert ok.response["result"]["isError"] is False
    assert ok.response["result"]["structuredContent"] == {"echo": "nginx"}

    denied_logs = await dispatch(
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {"name": "get_container_logs", "arguments": {}},
        },
        ctx=None,
        allow_logs=False,
        tools=TOOLS,
        server_version="0.9.1",
    )
    assert denied_logs.response is not None
    assert denied_logs.response["result"]["isError"] is True
    assert (
        "Allow container logs" in denied_logs.response["result"]["content"][0]["text"]
    )

    allowed_logs = await dispatch(
        {
            "jsonrpc": "2.0",
            "id": 6,
            "method": "tools/call",
            "params": {"name": "get_container_logs"},
        },
        ctx=None,
        allow_logs=True,
        tools=TOOLS,
        server_version="0.9.1",
    )
    assert allowed_logs.response is not None
    assert allowed_logs.response["result"]["isError"] is False

    tool_err = await dispatch(
        {
            "jsonrpc": "2.0",
            "id": 7,
            "method": "tools/call",
            "params": {"name": "echo", "arguments": {"name": "missing"}},
        },
        ctx=None,
        allow_logs=False,
        tools=TOOLS,
        server_version="0.9.1",
    )
    assert tool_err.response is not None
    assert tool_err.response["result"]["isError"] is True
    assert "list_containers" in tool_err.response["result"]["content"][0]["text"]

    bad_args = await dispatch(
        {
            "jsonrpc": "2.0",
            "id": 8,
            "method": "tools/call",
            "params": {"name": "echo", "arguments": {"extra": 1}},
        },
        ctx=None,
        allow_logs=False,
        tools=TOOLS,
        server_version="0.9.1",
    )
    assert bad_args.response is not None
    assert bad_args.response["result"]["isError"] is True

    unknown_tool = await dispatch(
        {
            "jsonrpc": "2.0",
            "id": 9,
            "method": "tools/call",
            "params": {"name": "nope", "arguments": {}},
        },
        ctx=None,
        allow_logs=False,
        tools=TOOLS,
        server_version="0.9.1",
    )
    assert unknown_tool.response is not None
    assert unknown_tool.response["result"]["isError"] is True

    crash = await dispatch(
        {
            "jsonrpc": "2.0",
            "id": 10,
            "method": "tools/call",
            "params": {"name": "echo", "arguments": {"name": "boom"}},
        },
        ctx=None,
        allow_logs=False,
        tools=TOOLS,
        server_version="0.9.1",
    )
    assert crash.response is not None
    assert crash.response["error"]["code"] == -32603
    assert "sensitive" not in crash.response["error"]["message"]


@pytest.mark.anyio
async def test_invalid_jsonrpc_envelopes_and_methods() -> None:
    bad_shape = await dispatch(
        ["batch"], ctx=None, allow_logs=False, tools=TOOLS, server_version="0.9.1"
    )
    assert bad_shape.response is not None
    assert bad_shape.response["error"]["code"] == -32600

    bad_version = await dispatch(
        {"jsonrpc": "1.0", "id": 1, "method": "ping"},
        ctx=None,
        allow_logs=False,
        tools=TOOLS,
        server_version="0.9.1",
    )
    assert bad_version.response is not None
    assert bad_version.response["error"]["code"] == -32600

    bad_id = await dispatch(
        {"jsonrpc": "2.0", "id": True, "method": "ping"},
        ctx=None,
        allow_logs=False,
        tools=TOOLS,
        server_version="0.9.1",
    )
    assert bad_id.response is not None
    assert bad_id.response["error"]["code"] == -32600

    unknown_method = await dispatch(
        {"jsonrpc": "2.0", "id": 1, "method": "resources/list"},
        ctx=None,
        allow_logs=False,
        tools=TOOLS,
        server_version="0.9.1",
    )
    assert unknown_method.response is not None
    assert unknown_method.response["error"]["code"] == -32601

    bad_params = await dispatch(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": "nope"},
        ctx=None,
        allow_logs=False,
        tools=TOOLS,
        server_version="0.9.1",
    )
    assert bad_params.response is not None
    assert bad_params.response["error"]["code"] == -32602

    missing_tool_name = await dispatch(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {}},
        ctx=None,
        allow_logs=False,
        tools=TOOLS,
        server_version="0.9.1",
    )
    assert missing_tool_name.response is not None
    assert missing_tool_name.response["error"]["code"] == -32602

    bad_arguments_type = await dispatch(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "echo", "arguments": "not-a-dict"},
        },
        ctx=None,
        allow_logs=False,
        tools=TOOLS,
        server_version="0.9.1",
    )
    assert bad_arguments_type.response is not None
    assert bad_arguments_type.response["error"]["code"] == -32602
