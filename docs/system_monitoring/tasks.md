# Tasks: System Anomaly Monitoring, Notification History, and Overview App Breakdown

- [x] Phase 1: Data model (`resource_alert`, `notification`, Alembic `0007`), cleanup (30 days), and `alert_preset` setting + presets module
- [x] Phase 2: Pure anomaly detection (`wt/alerts/detect.py`) and app attribution (`wt/alerts/attribute.py`) with unit and property tests
- [x] Phase 3: Shared LLM JSON client, LLM triage (`wt/alerts/triage.py`), notification history store (`wt/notify/history.py`), dispatch wiring, and alert monitor (`wt/alerts/monitor.py`)
- [x] Phase 4: `/api/notifications`, `Topic.NOTIFICATION` SSE, `wt/metrics/breakdown.py`, extended `/api/metrics/overview` & `/api/metrics/vm/history`, and `pnpm gen:api`
- [x] Phase 5: Frontend palette (`--series-4..7`), `NotificationBell`, `ActiveAlertsBanner`, `ResourceBreakdown`, stacked `MetricChart`, Overview sort, Settings preset, and docs
- [x] Phase 6: Full verification in `wt_dev` (`check.sh`, 100% backend coverage, frontend coverage & a11y, production build)
