# Design: Container Health (Uptime Check and Crash Alert)

## Goal

WT does its own health checks, so the admin can remove the healthchecks from the Compose files.

1. **Uptime check.** WT sends an HTTP GET to a URL at an interval. It sends a notification when the app is down and when it is up again.
2. **Crash alert.** WT sends a notification when a container stops with an error and does not start again in X minutes.

The Settings page has the defaults. The container page can change them for each container.

## Scope

- 4 new Settings values. 5 new nullable columns on `container` (Alembic `0009`). Null means "use the Settings default".
- 4 new `EventKind` values. The 7-day event list on the container page shows them.
- WT sends notifications through the current path (`notify_health`, kind `health`, bell and Web Push).
- The Health badge shows the uptime check result when the container has a URL.
- Export and Import include the new container columns.

### Not in scope

- TCP, ping, DNS, keyword or latency checks. Expected status per container.
- Checks of containers that WT cannot reach on the network.
- Mute, reminders while down, one notification per app.
- Changes to the Docker health alerts and the restart loop alerts. They stay as they are now.

## How the two features work together

The uptime check is active (WT sends a request). The crash alert is passive (WT reads the Docker events). The uptime check pauses while the container does not run, so one problem gives one alert.

| What happens | Uptime check | Crash alert | Alert |
|---|---|---|---|
| App hangs or gives errors, the container runs | ✔ | – | "down" |
| Crash, and it does not start again | paused | ✔ | "crashed" |
| Crash, and Docker restarts it immediately | – | wait cancelled | none |
| Crash loop | – | wait cancelled at each start | current restart loop alert |
| Manual stop, `compose down`, update | paused | ignored | none |
| Container with no URL (for example a DB) crashes | – | ✔ | "crashed" |

## Decisions

| # | Topic | Choice |
|---|---|---|
| D1 | Badge source | URL set: the badge shows the uptime check. No URL: the badge shows the Docker health. The list, the Overview and MCP use the same value. |
| D2 | Up rule | HTTP status 200 to 399 in 10 s. WT verifies TLS and does not follow redirects. Anything else is a failure. |
| D3 | Fail rule | After a failure, WT checks again after 60 s, up to N-1 more times. N failures in a row: "down". The first success: "up again". Then WT uses the normal interval again. While down, WT checks each 30 min (or at the normal interval, if it is shorter). |
| D4 | Not running | WT skips the uptime check while the container is not `running`. The crash alert covers that case. When the container runs again, WT checks after a 2 min grace. |
| D5 | Crash rule | A `die` event with an exit code that is not 0, and no `kill` or `stop` event in the 60 s before it (a manual stop). If no `start` event comes in X min, WT sends "crashed". A later `start` sends "runs again". An `oom` event adds "out of memory" to the message. Docker 29 order (Phase 1): `docker stop` gives `kill`, `kill`, `stop`, `die` (exit 137); an OOM gives `oom`, `die` (exit 137); a crash gives `die` only. |
| D6 | State | In memory, by container name, like the restart loop. After a WT restart, all uptime checks are "pending" and WT checks them in the first tick. An app that is still down alerts again. A crash wait that was not done is lost. |
| D7 | Intervals | Select list: 30 min, 1 h, 6 h, 12 h, 24 h. Default 6 h. |
| D8 | Export | Export and Import include the URL and the overrides. WT rejects URLs that contain a user name or a password, so the file has no secrets. |
| D9 | Network safety | WT uses `safe_async_client` (`wt/net.py`). It blocks loopback, link-local and the socket proxy host. LAN and Docker addresses are allowed. Only `http` and `https`. |
| D10 | Dependencies | None. WT already has `httpx`. |

## Settings (`wt/config.py`)

| Key | Type | Default | Use |
|---|---|---|---|
| `uptime_interval_minutes` | `Literal[30, 60, 360, 720, 1440]` | `360` | Normal interval of the uptime check. |
| `uptime_failures` | `int`, 1 to 10 | `3` | N failures in a row before "down". 1 = no retry. |
| `crash_alert` | `bool` | `true` | Crash alert on for containers with no override. |
| `crash_wait_minutes` | `int`, 1 to 1440 | `5` | X: wait for a restart before "crashed". |

Fixed values (constants, not settings): request timeout 10 s, retry delay 60 s, interval while down 30 min, grace after start 2 min, tick 30 s.

Old export files have no new keys. The defaults apply.

## Data model (`wt/db/models.py`, Alembic `0009`)

New columns on `container`. All are nullable. Null means "use the default".

| Column | Type | Use |
|---|---|---|
| `uptime_url` | `str \| None` | The URL. Null: no uptime check. Max 500 characters. |
| `uptime_interval_minutes` | `int \| None` | Override of the interval. |
| `uptime_failures` | `int \| None` | Override of N. |
| `crash_alert` | `bool \| None` | Override of the crash alert on/off. |
| `crash_wait_minutes` | `int \| None` | Override of X. |

New `EventKind` values: `down`, `up`, `crashed`, `crash_recovered`. The enum is stored as text, so the migration only adds the columns.

## Backend

### Docker events (`wt/docker/types.py`, `wt/docker/events.py`)

- Add `kill`, `stop` and `oom` to `EventAction`.
- Add `exit_code: int | None` to `DockerEvent`. It comes from `Actor.Attributes.exitCode` on `die`.
- `handle_event` does not inspect for `kill`, `stop` and `oom`. The container state does not change. Only the listener gets them.

### Crash alert (`wt/health/state.py`, pure)

Add to `_Container`:

- `manual_at: datetime | None`. The time of the last `kill` or `stop`. A `start` clears it.
- `oom: bool`. An `oom` sets it. A `start` clears it.
- `crashed_at: datetime | None`, `exit_code: int | None`. A `die` that is not manual (no `manual_at` in the 60 s before it) and has an exit code that is not 0 sets them.
- `crash_alerted: bool`.

Rules:

| Event | Change |
|---|---|
| `kill`, `stop` | `manual_at = time`, `crashed_at = None` |
| `oom` | `oom = True` |
| `die`, exit ≠ 0, not manual | `crashed_at = time` |
| `start` | `crashed_at = None`, flags cleared. If `crash_alerted`: give `CRASH_RECOVERED`. |
| tick | For each `crashed_at` older than the container's X (with the crash alert on): give `CRASHED` once. |

`tick` gets `waits: Mapping[str, timedelta | None]` by name. None means off. The monitor makes it from the DB rows and the Settings.

### Uptime check state (`wt/health/uptime.py`, pure)

```python
@dataclass(frozen=True)
class CheckResult:
    ok: bool
    # "HTTP 200", "HTTP 502", "Timeout", "TLS error", "Connection refused", ...
    detail: str
    time: datetime

class UptimeCheck:  # one per container name
    url: str
    down: bool = False
    failures: int = 0
    next_due: datetime
    last: CheckResult | None = None
```

- `due(now, running)`: True if running and `now >= next_due`.
- `apply(result, interval, n) -> EventKind | None`:
  - ok: `failures = 0`, `next_due = time + interval`. If `down`: give `UP`.
  - fail: `failures += 1`. If `failures >= n` and not `down`: give `DOWN`. Next due is `time + 60 s` while `failures < n`, else `time + min(interval, 30 min)`.
- `resume(now)`: the container runs again. `failures = 0`, `next_due = now + 2 min`. `down` stays, so the first success gives `UP`.
- A new or changed URL makes a new `UptimeCheck` (pending, due after `START_GRACE`). **Check now** runs it at once.

### Probe (`wt/health/probe.py`)

- `async def probe(client, url) -> CheckResult`. GET with `follow_redirects=False` and a 10 s timeout. WT reads the status only and does not read the body (`client.stream`).
- It maps exceptions to a short `detail` from the exception type. It does not use the raw message.

### Monitor (`wt/health/monitor.py`)

`HealthMonitor` gets a `probe` (`wt/health/probe.py`: `make_probe(docker_host)`; tests give a fake) and:

- `_uptime: dict[str, UptimeCheck]`.
- The health state tracks `running` by name (start, die, inspect). The uptime check runs only while it is true.
- `tick()`, each 30 s:
  1. It reads the container rows (about 25) and the Settings, and makes the effective config of each container (`wt/health/config.py`: the override, else the Settings value).
  2. It runs the crash tick with the waits.
  3. It syncs `_uptime` with the URLs: it adds, removes and replaces when the URL changes. A `start` event calls `resume`.
  4. It probes all due checks together (`asyncio.gather`), applies the results, and records each change.
- `check_now(name) -> UptimeCheck | None`: one probe now, for the button, with the saved URL. It counts like a scheduled check. None: no URL, or the container does not run.
- `uptime_status(name) -> UptimeCheck | None`: for the API.
- `_record(name, kind, time, detail)`: it saves the `Event` and calls `on_change(name, kind, detail)`.

### Messages (`wt/notify/messages.py`)

| Kind | Title | Body | Priority |
|---|---|---|---|
| `DOWN` | `{name} is down` | `{url}: {detail}` | high |
| `UP` | `{name} is up again` | `{url}: {detail}` | default |
| `CRASHED` | `{name} crashed` | `Exit code {n}. It did not start in {x} min.` (+ ` Out of memory.`) | high |
| `CRASH_RECOVERED` | `{name} runs again` | same as title | default |

`health_message(name, kind, detail=None)` uses `detail` as the body when it has one.

### API (`wt/api/containers.py`, `wt/api/health_config.py`)

- `ContainerOut.health`: D1. Uptime check: pending → `starting`, up → `healthy`, down → `unhealthy`. `health_label`: `Uptime pending`, `Up`, `Down`. Docker health: as now. Not running: as now.
- `ContainerDetail.health_config`: the 5 overrides (null = default), the select options (`interval_options`, `crash_alert_options`, the first option is the default, for example `"Default (6 h)"`) and the placeholder labels (`failures_default_label`, `crash_wait_default_label`).
- `ContainerDetail.uptime`: `{state, label, detail, last_checked}`, or null with no URL.
- `PUT /api/containers/{name}/health-config`: body has the 5 columns, as the text of each input (an empty text is null). WT validates the URL with `parse_http_url(allow_query=True)`, blocks the hosts of D9 ("This host is not allowed") and checks the range of each value. It gives the new `health_config`.
- `POST /api/containers/{name}/uptime-check`: `check_now`. It gives `uptime`. 409 with no URL or when the container is not running.
- `EVENT_LABELS`: `Down`, `Up again`, `Crashed`, `Runs again`.

`wt/api/settings.py`: `uptime_intervals` (minutes and label) for the Settings select. `wt/api/config_file.py`: `ContainerConfig` gets the 5 fields, all optional (old files stay valid). Import checks the uptime URL hosts too. `wt/mcp/tools.py`: the `health` filter text says "uptime check, else Docker health". No other change, because MCP uses `container_out`.

## Frontend

- **Settings page:** new section **Health checks** with 3 parts:
  - **Uptime check:** interval select and failures.
  - **Crash alert:** on/off checkbox and wait.
  - **Restart loop:** the current 2 fields move here.
- **Container page:** new card **Health checks**:
  - **Uptime check:** URL input, interval select (the first option is `Default (6 h)`), failures input (the placeholder is the default), **Check now** button and the last result (`Up · HTTP 200 · 10:32`).
  - **Crash alert:** select `Default (on)` / `On` / `Off`, and wait input (the placeholder is the default).
  - **Save** sends `PUT .../health-config` and shows the field errors from the API.
- All labels come from the API. Run `pnpm gen:api` after the backend change.

## Docs

- README: new section **Health checks** (uptime check, crash alert, restart loop). It tells the admin to remove a Compose healthcheck after adding a URL, so that the alerts do not repeat. Update the "All other settings" line.

## Tests (TDD)

- Unit: Settings ranges; `docker_event` exit code and new actions; crash rules (each row of the table, manual stop, `docker restart`, OOM, recreate); `UptimeCheck` (retries, down/up, resume, URL change, N = 1); probe status and errors (httpx mock transport); messages; health label mapping.
- API: `health-config` put/get, validation errors, `uptime-check` 200/409, Export/Import round trip, old export file.
- Migration: upgrade and downgrade of `0009`.
- Docker (`tests/docker`, real engine): `docker stop` gives no crash; a crash gives a crash with its exit code; an OOM gives a crash with OOM. It tests D5 through the socket proxy.
- Frontend: Settings section, container card (save, errors, check now), a11y.
