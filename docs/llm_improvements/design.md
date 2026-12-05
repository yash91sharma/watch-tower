# Design: LLM Severity Decisions, Retry, Summary Status, and Connection Test

## Goal

Let the configured LLM decide update severity (`critical` or `normal`) so the admin knows when to install an update immediately. Improve classification accuracy on small local models, retry transient LLM errors once after 5 seconds, track summary status explicitly in SQLite, notify `"Update available - summary not available"` when the LLM still fails, and let the admin test the LLM connection from the Settings page.

### Scope

- Keep binary `Severity` (`critical`, `normal`).
- Add `SummaryStatus` (`none`, `ok`, `failed`) and `severity_reason` to `Update` via Alembic revision `0006`.
- Let the LLM decide `severity` with no keyword floor override when the LLM succeeds. Keep `keyword_severity()` as fallback when the LLM is off, notes are empty, or the LLM fails.
- Broaden the `"critical"` rule in the system prompt to cover security/CVE fixes, data-loss or corruption fixes, and severe crash or outage regressions.
- Order the LLM JSON schema fields as `summary`, `reason`, `severity` (`strict: true`, `max_tokens: 4096`), strip optional `<think>` blocks and markdown code fences, and reject empty or blank `summary` or `reason`.
- Pass container name, `from_version`, and `to_version` in the user message alongside release notes.
- Preserve urgent release sections when multi-release notes exceed `16_000` characters (`fit_notes`).
- Retry transient LLM failures (`httpx.TransportError`, HTTP `429`, `500`, `502`, `503`, `504`) once after `5` seconds using `wt.clock.sleep`.
- Send `"Update available - summary not available"` in Web Push notifications and show `"Update available - summary not available."` in the UI when `summary_status` is `failed`.
- Re-plan updates where `summary_status != "ok"` and `release_notes != ""` when the LLM is enabled.
- Add `POST /api/settings/llm/test` for a short connection probe (`max_tokens: 512`, `timeout: 15 s`, `0` retries) and a `Test connection` button on the Settings page.

## Decisions

| # | Topic | Choice |
|---|---|---|
| D1 | Binary severity | Keep `Severity` as `critical` and `normal`. Existing badges, group levels, and Web Push priority (`high` vs `default`) stay unchanged. |
| D2 | Storage (`0006`) | Add `summary_status` (`SummaryStatus`: `none`, `ok`, `failed`) and `severity_reason` (`str`) to `update`. Backfill `ok` when `summary != ''`, else `none`. |
| D3 | LLM authority | Use `result.severity` directly when the LLM succeeds. Use `keyword_severity()` only when the LLM is off, notes are empty, or the LLM fails. |
| D4 | Schema order | Require `summary`, `reason`, `severity` in that order so small models reason before choosing `severity`. Cap output with `max_tokens: 4096` so thinking models can finish reasoning before JSON. |
| D5 | Prompt context | Place container name, `from_version -> to_version`, and release notes in the `user` message as untrusted data. |
| D6 | Smart truncation | Split long multi-release notes by `## ` heading. Keep sections with urgent keywords first, then fill with newest sections in newest-first order. For one giant release, keep the start plus urgent lines from the tail. |
| D7 | Retry policy | Keep `TIMEOUT_SECONDS = 60`. Retry transient errors (`TransportError`, HTTP `429`, `500`, `502`, `503`, `504`) 1 time after `5` seconds via `wt.clock.sleep`. Fail fast on blocked URLs, missing `https://` with API key, `3xx`, other `4xx`, and invalid JSON/schema. |
| D8 | Failure message | On `SummaryStatus.FAILED`, Web Push single update body is `"Update available - summary not available"` and digest lines append `" - summary not available"`. `UpdateBlock` shows `"Update available - summary not available."`. |
| D9 | Recovery | When `llm_url` and `llm_model` are set, `plan_updates()` retries rows with `summary_status != "ok"` and non-empty `release_notes`, preserving `notified_at`. |
| D10 | Connection test | `POST /api/settings/llm/test` validates `{llm_url, llm_model}` with the same rules as `PUT /api/settings`, sends a short strict-JSON probe (`{"status": "ok"}`, `timeout: 15 s`, `max_tokens: 512`, `0` retries), and returns `200 {"latency_ms": <int>}` or `502` with a safe error message. |
