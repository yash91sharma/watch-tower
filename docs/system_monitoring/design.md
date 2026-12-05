# Design: System Anomaly Monitoring, Notification History, and Overview App Breakdown

## Goal

Watch Tower (WT) monitors VM and container resource metrics for anomalies, finds the apps that cause them, writes a 1-line summary (with optional local LLM triage), sends Web Push notifications on open, shows active alert banners on Overview, keeps a clearable notification history in the header bell, and shows live and historical per-app resource usage on Overview.

## Scope

- Monitor 7 signals using simple presets (`off`, `low`, `medium` default, `high`):
  - VM CPU % (hard cap + EWMA/MAD baseline with floor)
  - VM Memory % (hard cap + sharp rise above 6 h median)
  - VM Load (`load_5 / cores`, hard cap + EWMA/MAD baseline with floor)
  - VM Disk Space % (hard cap)
  - VM Swap % when swap exists (hard cap)
  - Single-container runaway CPU (cores used above cap and container baseline)
  - Container Memory near explicit `mem_limit` (`0 < mem_limit < vm.mem_total`)
- Evaluate rules once per completed 1-minute sample after `Sampler` writes `1m` rows.
- Attribute VM alerts to top Compose apps and containers, plus an untracked `"VM overhead"` bucket.
- Call the configured LLM automatically on new alert open (`15 s` timeout, `0` retries, `max_tokens: 1024`) with metric context and trimmed container logs (`40` lines, `4_000` chars). Fall back to deterministic text on failure, timeout, disk alerts, VM memory > 92%, or when the offending container is the LLM itself.
- Send Web Push notifications on alert open only. Resolve alerts silently via hysteresis.
- Store active and resolved alerts in `resource_alert` and all sent notifications (`alert`, `health`, `update`, `custom`; excluding test push) in `notification` via Alembic revision `0007`. Retain resolved alerts and notifications for 30 days.
- Add `/api/notifications` (`GET`, `POST /read`, `DELETE /{id}`, `DELETE`) and `Topic.NOTIFICATION` SSE updates for a top-bar Notification Bell popover.
- Extend `GET /api/metrics/overview` with `active_alerts`, `breakdown` (Top 5 apps + Other + VM overhead for CPU, Memory, Disk I/O), and `?sort=name|cpu|memory`.
- Extend `GET /api/metrics/vm/history` with `?view=total|by_app` (stacked area series for CPU, Memory, Disk I/O; note on VM-wide Load).

## Decisions

| # | Topic | Choice |
|---|---|---|
| D1 | Detection method | Hard caps + rolling median/MAD statistical baseline with 15-minute baseline exclusion, 6-hour warm-up, minimum floors, sustained windows, hysteresis recovery, and cooldowns. |
| D2 | Default preset | `alert_preset = "medium"` by default. Presets: `off`, `low`, `medium`, `high`. |
| D3 | Alert push policy | Send Web Push on alert open only. Resolve silently when hysteresis clears. |
| D4 | LLM triage | Run automatically when `llm_url` and `llm_model` are set. Guard against overload (RAM > 92%), self-triggering LLM container, and prompt injection from container logs. |
| D5 | Notification inbox | Replace a separate Alerts page with a top-bar Bell popover (`GET /api/notifications`, mark read on open, clear one, clear all) covering `alert`, `health`, `update`, and `custom` notifications. |
| D6 | Overview viz | Compact live Top-5 breakdown panel (`CPU` / `Memory` / `Disk I/O`), `"Total"` / `"By app"` stacked chart toggle on VM charts, active alert banner, and backend-driven `Sort by` (`Name` / `CPU` / `Memory`) on the Apps list. |
| D7 | Thin frontend | Backend computes all thresholds, baselines, attribution, sorting, Top-5 aggregation, stacked series, preset descriptions, and labels. |
