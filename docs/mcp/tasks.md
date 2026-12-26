# Tasks: Read-Only MCP Server

Design: `design.md` (this folder). Do the phases in sequence.

Rules:
- TDD: write the failing test first. Then write the code.
- Run all tools in `wt_dev`. Name temporary test containers `wt_test_<suffix>`.
- Thin frontend: the backend makes all decisions and validation.

- [x] Phase 1: Storage (`McpToken`, Alembic `0008`), `reset_admin` cleanup, `wt/cli.py` help text, and `wt/auth/mcp_tokens.py`
- [x] Phase 2: Protected `/api/mcp-tokens` router (`wt/api/mcp_tokens.py`) and `pnpm gen:api`
- [x] Phase 3: Pure MCP core (`wt/mcp/log_lines.py`, `wt/mcp/summarize.py`, `wt/mcp/protocol.py`)
- [x] Phase 4: Read-only tools (`wt/mcp/tools.py`), `/mcp` router (`wt/mcp/router.py`), `AppContext` limits, and `SecurityHeadersMiddleware`/`static.py` updates
- [x] Phase 5: Frontend Settings UI (`McpTokens.tsx`, `SettingsPage.tsx`, `queries.ts`, `types.ts`, `vite.config.ts`)
- [x] Phase 6: E2E CUJ suite (`17-mcp.spec.ts`, `11-cli-reset.spec.ts`, Settings visual baselines), `README.md`, `mutmut`, and full verification (`check.sh`, contract, docker, mutation, `e2e/run.sh`)
