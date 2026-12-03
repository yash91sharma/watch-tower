# Design: Per-Tab Session Lock and 5-Minute Idle Timeout

## Goal

WT requires a fresh passkey (fingerprint) or Password + TOTP unlock whenever the admin opens the PWA, opens a new browser tab, reloads a page, or leaves the app idle or hidden for 5 minutes. Continuous active use stays unlocked with no prompts. The backend enforces all session rules so that a wrong person cannot read private data through another tab, a restarted PWA, or browser developer tools.

### Scope
 - Replace the single 30-day persistent `wt_session` cookie with a server-enforced split-token session: an `HttpOnly` browser-session cookie (`wt_browser`, no `Max-Age`) plus a per-tab `Authorization: Bearer <tab_token>` kept only in browser memory (RAM).
 - Add `browser_hash` to `AuthSession` (Alembic revision `0005`) and clear old sessions on upgrade.
 - Enforce fixed `MAX_IDLE = 5 minutes` and `MAX_LIFETIME = 12 hours` on the backend.
 - Decouple session renewal from background `GET` and SSE traffic: only `POST /api/auth/keepalive` (sent on real user input) and mutating API requests extend the idle window.
 - Add a frontend session-lock monitor (`useSessionLock`): activity-driven keepalive, wall-clock idle and background timeout checks (`visibilitychange`, `pageshow`), best-effort `pagehide` logout, and an instant opaque privacy cover while hidden.
 - Replace `EventSource` with a shared `fetch()` SSE reader (`api/sse.ts`) and replace `<a download>` links with authenticated `fetch()` Blob downloads (`lib/download.ts`).
 - Keep the requested path across lock/redirect so unlock (and Web Push notification taps) return the admin to the same page.

### Not in scope
 - Configurable timeout values in UI Settings (idle timeout stays fixed at 5 minutes).
 - Keeping sessions unlocked across page reload (`F5` / pull-to-refresh) or across tabs.
 - Automatic `navigator.credentials.get()` on page load without a user tap (browsers block this with `NotAllowedError`).
 - Removing Password + TOTP fallback login.

## Decisions

| # | Topic | Choice |
|---|---|---|
| D1 | Split-token auth | Every protected request needs two proofs: `wt_browser` (`HttpOnly`, `Secure`, `SameSite=Strict`, no `Max-Age`) and `Authorization: Bearer <tab_token>`. `AuthSession` stores SHA-256 hashes of both (`browser_hash`, `token_hash`). |
| D2 | RAM-only tab token | The frontend keeps `tab_token` strictly in JS module memory (never in `sessionStorage` or `localStorage`). A cold PWA launch, a new tab, a duplicate tab, or a page reload starts with no token and gets `401` from the backend. |
| D3 | Multi-tab coexistence | On login or setup finish, the backend reuses the request's `wt_browser` cookie if it is valid (length 32..128), else creates a new one. Each tab gets its own `AuthSession` row and `tab_token`. Single-tab `POST /api/auth/logout` deletes only that tab's row and keeps `wt_browser`. `POST /api/auth/logout?all=true` deletes all rows and clears `wt_browser`. |
| D4 | Legacy cookie cleanup | Login and logout also clear the legacy `wt_session` cookie so upgraded browsers drop it at once. |
| D5 | Fixed timeouts | `MAX_IDLE = timedelta(minutes=5)` and `MAX_LIFETIME = timedelta(hours=12)` in `wt/auth/sessions.py`. `GET /api/auth/state` and `POST /api/auth/keepalive` return `idle_timeout_seconds` and `expires_at` so the frontend does not hardcode policy values. |
| D6 | Decoupled renewal | `require_session` runs a read-only validity check on `GET`/`HEAD`/`OPTIONS` so background SSE metrics fetches never extend an idle session. User writes (`POST`/`PUT`/`PATCH`/`DELETE`) and `POST /api/auth/keepalive` extend `expires` up to `min(now + 5 min, created + 12 h)`. |
| D7 | Activity keepalive | While logged in and visible (`!document.hidden`), the frontend tracks real user input (`pointerdown`, `keydown`, `wheel`, `touchstart`, `scroll`). It sends `POST /api/auth/keepalive` at most once every 60 seconds when input occurred since the last keepalive. Staring at the screen with no input for 5 minutes locks the app. |
| D8 | Visibility, bfcache and privacy cover | When `document.hidden` becomes `true`, the app shows an opaque full-screen cover (WT logo on theme background), pauses keepalives, pauses `/api/stream`, and records `hiddenAt`. On return (or `pageshow` with `event.persisted`), if wall-clock elapsed time is `>= 5 minutes`, the app locks immediately before hiding the cover. Otherwise it checks `GET /api/auth/state` (or keepalive) and removes the cover only when valid. The app never locks on `window.blur` so OS passkey dialogs are not interrupted. |
| D9 | Close / reload cleanup | On `pagehide`, if a `tab_token` exists in memory, the frontend sends a best-effort `fetch("/api/auth/logout", { method: "POST", keepalive: true, ... })`. Even if the mobile OS kills the PWA without firing `pagehide`, the empty RAM token on reopen and the 5-minute server timeout still protect the app. |
| D10 | SSE and downloads | Zero new dependencies. Add `frontend/src/api/sse.ts` using native `fetch()` + `ReadableStream` + `TextDecoder` so SSE streams send `Authorization: Bearer` and detect HTTP `401` directly. Add `frontend/src/lib/download.ts` for `/api/containers/{name}/logs.txt` and `/api/config/export`. |
| D11 | Route preservation | `AuthGuard` and `onUnauthorized` store the current safe internal path (`pathname + search`) in router location state (`from`) when redirecting to `/login`. After login or passkey unlock, `LoginPage` returns to that path. |
| D12 | E2E test harness | No test backdoors in app code. `e2e/helpers/admin.ts` captures `tab_token` from the login response and uses Playwright `context.addCookies` + `context.setExtraHTTPHeaders({ Authorization: "Bearer ..." })` for `useSession()` specs, while calling `POST /api/auth/keepalive` to keep the shared test session fresh. Lock/reload specs run without `useSession()` to verify real browser behavior. |

## Design

### Data flow

```
Cold PWA open / New tab / Page reload:
  1. RAM tab_token is null.
  2. AuthGuard calls GET /api/auth/state (no Bearer header) -> {logged_in: false, has_passkeys: true, ...}
  3. AuthGuard redirects to /login with state {from: currentPath}.
  4. Admin taps "Use a passkey" (or submits Password + TOTP):
       POST /api/auth/passkey/finish (or /login)
       '- reuse valid wt_browser cookie (or set new HttpOnly session cookie) + clear legacy wt_session
       '- create AuthSession(token_hash, browser_hash, created, expires=now+5m, last_seen=now)
       '- return AuthSessionOut {setup_required, logged_in: true, has_passkeys, idle_timeout_seconds: 300, expires_at, tab_token}
  5. Frontend stores tab_token in RAM, sets auth state, navigates to `from` (or "/").

Continuous active usage:
  1. User clicks, taps, scrolls, or types while page is visible -> updates lastActivityAt.
  2. Every <= 60 s (only if new input occurred): POST /api/auth/keepalive (wt_browser + Bearer tab_token)
       '- backend checks (browser_hash, token_hash) + expires > now
       '- backend sets expires = min(now + 5 min, created + 12 h)
       '- returns {expires_at, idle_timeout_seconds: 300}
  3. Background GET /api/metrics/overview (from SSE) checks session read-only; does NOT extend expires.

Background / Idle >= 5 minutes:
  1. On document.hidden = true: show opaque PrivacyCover, pause /api/stream, record hiddenAt.
  2. If idle >= 5 min in foreground OR hidden >= 5 min on resume / bfcache pageshow:
       '- clear RAM tab_token, clearSessionCache(queryClient), close SSE streams
       '- best-effort POST /api/auth/logout
       '- redirect to /login (preserving current path) while keeping cover up until /login mounts.
  3. Server also stops SSE within 15 s (SESSION_CHECK_SECONDS) and returns 401 on any API call after expires.
```

### Storage (`wt/db/models.py` and Alembic `0005`)

- Table `session` (`AuthSession`):
  - `token_hash: str` (PK, SHA-256 hex of `tab_token`).
  - `browser_hash: str` (non-null, SHA-256 hex of `wt_browser`).
  - `created: datetime` (`UTCDateTime`).
  - `expires: datetime` (`UTCDateTime`).
  - `last_seen: datetime` (`UTCDateTime`).
- Migration `0005_session_lock.py`:
  - `upgrade()`: `DELETE FROM session`, then add non-null `browser_hash` column.
  - `downgrade()`: `DELETE FROM session`, then drop `browser_hash` column.
- Existing `wt/db/cleanup.py` continues to delete expired `AuthSession` rows (`expires <= now`).

### Backend API

Public routes (`/api/auth`):

| Route | Behavior |
|---|---|
| `GET /api/auth/state` | Validates `(wt_browser, Bearer tab_token)` read-only. Returns `AuthState`: `{setup_required, logged_in, has_passkeys, idle_timeout_seconds, expires_at}`. |
| `POST /api/auth/setup/finish` | Creates admin + session, sets/reuses `wt_browser`, clears `wt_session`, returns `AuthSessionOut` (includes `tab_token`). |
| `POST /api/auth/login` | Verifies password + TOTP, sets/reuses `wt_browser`, clears `wt_session`, returns `AuthSessionOut` (includes `tab_token`). |
| `POST /api/auth/passkey/finish` | Verifies WebAuthn assertion, sets/reuses `wt_browser`, clears `wt_session`, returns `AuthSessionOut` (includes `tab_token`). |
| `POST /api/auth/keepalive` | Requires valid `(wt_browser, Bearer tab_token)` (else `401`). Extends `expires` up to `min(now + 5 min, created + 12 h)`. Returns `{expires_at, idle_timeout_seconds}`. |
| `POST /api/auth/logout` | Validates `(wt_browser, Bearer tab_token)`. Deletes only that tab's `AuthSession` (or all rows and clears `wt_browser` when `?all=true`). Always clears legacy `wt_session`. Publishes `Topic.AUTH`. Returns `204`. |

Protected routes (`require_session` in `wt/api/deps.py`):
- Extracts `wt_browser` cookie and `Authorization: Bearer <tab_token>`.
- `GET` / `HEAD` / `OPTIONS`: read-only check (`sessions.is_session_valid`).
- `POST` / `PUT` / `PATCH` / `DELETE`: extends session (`sessions.touch_session`).
- Missing, mismatched, or expired credentials return `401`.
- SSE routes (`/api/stream`, `/api/containers/{name}/logs`) pass `(browser_hash, token_hash)` to the 15-second `session_is_valid` check and stop immediately on `Topic.AUTH` revocation or expiry.

### Frontend and PWA

- `frontend/src/lib/sessionLock.ts`:
  - RAM-only token store (`getTabToken`, `setTabToken`, `clearTabToken`).
  - `safeReturnPath(raw)` validator for redirect-after-login.
  - `useSessionLock` hook: activity listeners (`pointerdown`, `keydown`, `wheel`, `touchstart`, `scroll`), 60-second throttled `POST /api/auth/keepalive`, 15-second wall-clock idle check, `visibilitychange` + `pageshow` handling, and best-effort `pagehide` logout.
- `frontend/src/api/client.ts`:
  - Request middleware attaches `Authorization: Bearer <tab_token>` when present.
  - `401` middleware triggers `onUnauthorized` (except `/api/auth/login`, `/api/auth/passkey/*`, `/api/auth/setup/*`). Note: a `401` on `/api/auth/keepalive` *does* trigger `onUnauthorized` and locks the app.
- `frontend/src/api/sse.ts`:
  - Shared `fetch()` SSE client with `Authorization: Bearer`, line/event framing (`event:`, `data:`, blank line dispatch, comments ignored), abort support, and immediate `onUnauthorized` on `401`.
- `frontend/src/api/useEventStream.ts` and `frontend/src/api/useLogStream.ts`:
  - Use `connectSse` instead of `EventSource`.
  - `useEventStream` pauses while hidden and reconnects (with query invalidation) when visible and unlocked.
- `frontend/src/lib/download.ts`:
  - Authenticated `fetch()` Blob download helper used by `LogsPage.tsx` (`logs.txt`) and `ConfigFile.tsx` (`config/export`).
- `frontend/src/components/Layout.tsx`:
  - Mounts `useSessionLock` and renders the opaque `PrivacyCover` overlay whenever hidden or verifying resume.
- `frontend/src/components/AuthGuard.tsx` and `frontend/src/pages/LoginPage.tsx`:
  - Save current path in router state on redirect to `/login`; return to that path after login or passkey unlock.
  - `LoginPage` and `SetupPage` store `result.tab_token` via `setTabToken()` before updating `authStateQuery`.

### Behavior verification matrix

| Scenario | Server state | Client behavior |
|---|---|---|
| Fresh PWA open on phone | No Bearer token -> `401` | Opens `/login` (1-tap passkey). |
| New tab or duplicate tab on web | No Bearer token -> `401` | Opens `/login`; other open tabs keep working. |
| Page refresh (`F5` / pull-to-refresh) | `pagehide` logs out old row; RAM empty -> `401` | Opens `/login`; unlock returns to same route. |
| App backgrounded < 5 min, then resumed | Session valid | Privacy cover hides app-switcher frame; resumes smoothly with no prompt. |
| App backgrounded >= 5 min, then resumed | Session expired (`401`) | Privacy cover stays up; cache wiped; opens `/login`. |
| Open tab untouched >= 5 min | No keepalive; expires at 5 min | Wall-clock check locks UI; server drops SSE and returns `401`. |
| Continuous active use (< 12 h) | Keepalive extends `expires` every 60 s | Stays unlocked with no prompts. |
| Continuous use reaches 12 h | `expires` hits `created + 12 h` | Server returns `401`; locks cleanly. |
