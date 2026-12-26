# Design: Read-Only MCP Server

## Goal

Watch Tower (WT) exposes a strictly read-only Model Context Protocol (MCP) server at `/mcp`. Open WebUI (local or LAN/Tailscale) and custom AI agents call this endpoint with a named Bearer token to query home-lab metrics, container status, updates, alerts, notifications, and optional container logs in chat.

### Scope

- Add an `mcp_token` table in SQLite (Alembic revision `0008`) that stores only SHA-256 token hashes, short prefixes, labels, per-token `allow_logs` flags, creation times, and last-used times.
- Add protected token management routes at `/api/mcp-tokens` (`GET`, `POST`, `PATCH /{id}`, `DELETE /{id}`) and an **MCP** section (`McpTokens.tsx`) on the Settings page.
- Add a zero-dependency, stateless JSON-RPC 2.0 Streamable HTTP handler at `/mcp` (`wt/mcp/`) with 7 base read-only tools plus 1 log-gated tool (`get_container_logs`).
- Enforce transport and data safety: `wt-socket-proxy` stays `POST=0`, auth and call rate limits isolate MCP from web login, `Origin`/`Sec-Fetch-Site` checks block cross-origin browser calls, log output is capped, and `wt.enable=false` containers stay hidden.
- Update `wt reset-admin` to delete all MCP tokens. Keep MCP tokens on `wt revoke-sessions`.

### Not in Scope

- Mutating Docker or WT actions (no container control, version check trigger, or push send).
- MCP Prompts, MCP Resources, or OAuth 2.1.
- Exporting or importing MCP tokens in `/api/config/*`.

## Decisions

| # | Topic | Choice |
| --- | --- | --- |
| D1 | Dependencies | Zero new Python or JS dependencies. Use FastAPI and Pydantic v2 already in WT. |
| D2 | Transport | Stateless Streamable HTTP at `POST /mcp` returning JSON (`200`) for requests and `202` empty for notifications. Authenticated `GET`/`DELETE /mcp` return `405` with `Allow: POST`. |
| D3 | Protocol versions | Support `2025-11-25`, `2025-06-18`, `2025-03-26`, and `2024-11-05`. Echo a supported version on `initialize`, else return `2025-11-25`. |
| D4 | Auth and tokens | Named Bearer tokens (`wtm_` + 32 random URL-safe bytes) managed in Settings (`MAX_MCP_TOKENS = 20`). Shown once at creation; stored as SHA-256 hashes. No expiry until revoked. `/mcp` rejects all calls when no tokens exist. |
| D5 | Log access control | Per-token `allow_logs` flag (default `false`), editable in Settings. When `false`, WT omits `get_container_logs` from `tools/list` and blocks direct calls. When `true`, WT caps logs to `200` lines / `12 KB` and marks lines as untrusted data. WT does not remove secrets: an app must not write them to its log. |
| D6 | Model tuning | Optimize for 7B–32B local models: 7–8 orthogonal tools, flat schemas (`additionalProperties: false`), pre-computed metric stats (`min`, `avg`, `p95`, `max`, peak time), and typo suggestions on unknown container names. |
| D7 | Security and limits | Dedicated `mcp_limit` (`LoginLimit`, 5 failures -> 15 min block) and `mcp_call_limit` (`WindowLimit`, 120 calls/min), max `4` concurrent log reads, `64 KiB` max body (`413`), `Origin`/`Sec-Fetch-Site` check (`403`), `Content-Type: application/json` (`415`), `Cache-Control: no-store, private`, and audit logs with `token_prefix` only. |
| D8 | Admin reset vs session revoke | `wt reset-admin` deletes `McpToken` rows. `wt revoke-sessions` keeps `McpToken` rows. |

## Design

### Storage (`wt/db/models.py`, Alembic `0008`)

- Table `mcp_token`:
  - `id`: integer PK.
  - `token_hash`: `str`, unique SHA-256 hex digest (`uq_mcp_token_token_hash`).
  - `token_prefix`: `str` (`wtm_` + first 6 chars of random body, 10 chars total).
  - `label`: `str` (`1..64` chars, trimmed).
  - `allow_logs`: `bool` (default `false`).
  - `created`: `UTCDateTime`.
  - `last_used`: `UTCDateTime | None`.
- Cap: `MAX_MCP_TOKENS = 20` (`409 Conflict` when full).

### Settings API (`/api/mcp-tokens`, session auth required)

| Route | Action |
| --- | --- |
| `GET /api/mcp-tokens` | Returns `{endpoint_path: "/mcp", tokens: [...]}` ordered oldest first. Never returns hashes or secrets. |
| `POST /api/mcp-tokens` | Body `{label, allow_logs?}`. Creates a token (`201`) and returns `{token, secret}` once. Returns `409` at cap. |
| `PATCH /api/mcp-tokens/{token_id}` | Body `{allow_logs}`. Updates log permission and returns `McpTokenOut` (`404` if missing). |
| `DELETE /api/mcp-tokens/{token_id}` | Deletes the token (`204`, or `404` if missing). |

### MCP Endpoint (`/mcp`, Bearer token auth)

- `POST /mcp`: checks `mcp_limit`, validates Bearer token via `authenticate_mcp_token`, checks `mcp_call_limit`, validates `MCP-Protocol-Version` when present, enforces `64 KiB` body limit, dispatches JSON-RPC 2.0 (`initialize`, `notifications/initialized`, `notifications/cancelled`, `ping`, `tools/list`, `tools/call`), and writes a structured audit log (`token_prefix`, `method`, `tool`, `status`, `ms`).
- `GET /mcp` and `DELETE /mcp`: authenticate first (`401` on invalid/missing token), then return `405` with `Allow: POST`.

### Read-Only Tools (`wt/mcp/tools.py`)

All tools set `readOnlyHint: true`, `destructiveHint: false`, `idempotentHint: true`, `openWorldHint: false`.

1. `get_homelab_overview`: live VM metrics, container/alert/update/notification counts, problem lists, and Top-5 apps.
2. `list_containers`: filterable compact container list (`project`, `state`, `health`, `has_update`).
3. `get_container_detail`: live metrics, state, health, update summary (optional truncated release notes), and 7-day events; typo hints on error.
4. `get_metrics_summary`: `min`, `avg`, `p95`, `max`, `peak_time`, and `latest` for VM (+ top apps) or one container over `1h`..`30d`.
5. `list_updates`: available updates filtered by `severity`, plus last check status.
6. `list_alerts`: active or resolved resource alerts (up to 30 days).
7. `list_notifications`: recent notifications with unread count and `kind`/`unread_only` filters.
8. `get_container_logs` *(only when `allow_logs=true`)*: bounded (`<= 200` lines, `<= 12 KB`), stream/text-filtered logs marked as untrusted data.
