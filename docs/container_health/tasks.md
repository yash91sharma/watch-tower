# Tasks: Container Health (Uptime Check and Crash Alert)

For each task: write the failing test first, then the code. Run all tools in `wt_dev`.

- [x] Phase 1: Real Docker check of D5 (`tests/docker/test_events.py`). Confirm the event order for `docker stop`, a crash and an OOM kill. If it is not the same as D5, stop and update the design.
- [x] Phase 2: Data. Add the Settings keys (`wt/config.py`), the `container` columns and the `EventKind` values (`wt/db/models.py`), and Alembic `0009`. Add the migration test.
- [x] Phase 3: Docker events. Add `kill`, `stop`, `oom` and `exit_code` (`wt/docker/types.py`). Do not inspect for them (`wt/docker/events.py`).
- [x] Phase 4: Crash alert. Add the pure rules to `wt/health/state.py`, then the wiring in `HealthMonitor.tick` (the waits from the DB and the Settings).
- [x] Phase 5: Uptime check. Add the pure `wt/health/uptime.py`, `wt/health/probe.py`, then the `HealthMonitor` tick, `check_now` and `uptime_status`.
- [x] Phase 6: Notifications. Add `detail` to `on_change`, `notify_health` and `health_message`. Add the 4 message texts.
- [x] Phase 7: API. Change the health mapping (D1), `health_config` and `uptime` on the detail, `PUT .../health-config`, `POST .../uptime-check`, event labels, Export/Import fields, MCP text. Run `pnpm gen:api`.
- [x] Phase 8: Frontend. Add the Settings **Health checks** section and the container **Health checks** card, with tests and a11y.
- [x] Phase 9: Docs. Add the README **Health checks** section.
- [ ] Phase 10: Full check in `wt_dev` (`check.sh`, 100% backend coverage, frontend coverage, production build). Do a manual test with 2 or 3 real apps. Done: `check.sh`, the Docker tests and E2E. Open: the manual test.
