# Tasks: Per-Tab Session Lock and 5-Minute Idle Timeout

Design: `design.md` (this folder). Do the sections in sequence, and the tasks in a section in sequence.

Rules:
 - TDD: write the failing test (**Test**) first. Then write the code.
 - Run all tools in `wt_dev`. Name test containers `wt_test_<suffix>`.
 - Thin frontend: the backend makes all decisions and validation.

## 1. Backend: storage and split-token sessions

- [x] **1.1** Add `browser_hash: str` to `AuthSession` in `wt/db/models.py` and add Alembic migration `0005_session_lock.py` (clears old `session` rows, adds non-null `browser_hash`, and drops it on downgrade).
  - **Test:** upgrade from `0001`, `0002`, `0003`, `0004` and the SQL dumps (`0.0.0.sql`, `0.5.0.sql`, `0.7.0.sql`). Existing rows in `session` are cleared on upgrade. `alembic check` finds no drift. Downgrade removes `browser_hash`.
- [x] **1.2** Update `wt/auth/sessions.py`: set `BROWSER_COOKIE = "wt_browser"`, `LEGACY_COOKIE = "wt_session"`, `MAX_IDLE = timedelta(minutes=5)` and `MAX_LIFETIME = timedelta(hours=12)`. Update `create_session`, `is_session_valid`, `get_valid_session`, `touch_session` and `delete_session` to require and verify both `browser_hash` and `token_hash` (constant-time comparison). Keep `is_session_valid` and `get_valid_session` strictly read-only.
  - **Test:** valid `(browser_token, tab_token)` pair succeeds; mismatched `browser_token` or `tab_token` fails; session expires after 5 minutes idle; `is_session_valid` does not extend expiry; `touch_session` extends up to 5 minutes and caps at 12 hours; `delete_session` deletes only the matching pair; two tabs sharing one `browser_token` stay independent.

## 2. Backend: API auth, keepalive and SSE

- [x] **2.1** Update `wt/api/deps.py`, `wt/api/auth.py`, `wt/api/sse.py`, `wt/api/stream.py` and `wt/api/logs.py`:
  - Parse `Authorization: Bearer <tab_token>` alongside `wt_browser` cookie.
  - Set `wt_browser` as a browser-session cookie (no `max_age`), reusing a valid existing cookie on login/setup, and clear legacy `wt_session`.
  - Update `AuthState` (`idle_timeout_seconds`, `expires_at`) and return `AuthSessionOut` (with `tab_token`) on setup finish, login and passkey login finish.
  - Add `POST /api/auth/keepalive` returning `{expires_at, idle_timeout_seconds}`.
  - Update `require_session`: read-only check on `GET`/`HEAD`/`OPTIONS`, `touch_session` on mutating methods (`POST`/`PUT`/`PATCH`/`DELETE`).
  - Update `POST /api/auth/logout` (single-tab keeps `wt_browser`; `?all=true` deletes all sessions and clears `wt_browser`) and update SSE session checks (`stream.py`, `logs.py`) to verify `(browser_hash, token_hash)`.
  - Run `pnpm gen:api` to refresh `openapi.json` and `schema.d.ts`.
  - **Test:** `GET /api/auth/state` rejects missing Bearer token or wrong `wt_browser`; login/passkey/setup return `tab_token` and set `wt_browser` with no `Max-Age` and clear `wt_session`; logging in on Tab 2 reuses `wt_browser` without breaking Tab 1; `GET /api/metrics/overview` does NOT extend session expiry; `POST /api/auth/keepalive` and write routes extend expiry up to 12 hours; single-tab logout does not revoke Tab 1; `?all=true` revokes all tabs and clears `wt_browser`; SSE drops when session expires or is revoked; OpenAPI and Schemathesis contract tests (`test_schemathesis.py`) pass.

## 3. Frontend: RAM token, fetch SSE, downloads and session lock

- [x] **3.1** Add `frontend/src/lib/sessionLock.ts` (RAM-only `tabToken` store, `safeReturnPath`, and `useSessionLock` hook with user-activity listeners, 60-second throttled keepalive, 15-second wall-clock idle check, `visibilitychange` + `pageshow` handling, and best-effort `pagehide` logout) and update `frontend/src/api/client.ts` to attach `Authorization: Bearer` and lock on `401` (including `/api/auth/keepalive`).
  - **Test:** token stays in RAM only (not in `sessionStorage` or `localStorage`); requests attach `Authorization: Bearer`; activity sends throttled keepalive at most once per 60 s; 5-minute foreground idle locks and calls logout; hiding sets privacy cover; resuming after < 5 min verifies and uncovers; resuming after >= 5 min locks before uncovering; `pageshow` (`persisted: true`) checks elapsed time; `window.blur` does NOT lock; `pagehide` fires keepalive logout; `safeReturnPath` rejects external or auth URLs.
- [x] **3.2** Add `frontend/src/api/sse.ts` (`fetch()` SSE parser with `Authorization: Bearer` and direct `401` handling) and `frontend/src/lib/download.ts` (authenticated `fetch()` Blob download). Update `useEventStream.ts`, `useLogStream.ts`, `LogsPage.tsx` and `ConfigFile.tsx`.
  - **Test:** `connectSse` parses multi-line `data:` and named `event:` frames, sends Bearer header, aborts cleanly, and triggers `onUnauthorized` on `401`; `useEventStream` pauses while `document.hidden` and reconnects on visible; `useLogStream` streams and stops on `401`/error; `downloadFile` downloads with filename from `Content-Disposition` and handles `401` cleanly.
- [x] **3.3** Wire `Layout.tsx` (`useSessionLock` + opaque `PrivacyCover`), `AuthGuard.tsx`, `App.tsx`, `LoginPage.tsx` and `SetupPage.tsx` (save/restore `from` path, store `tab_token` in RAM on auth success, clear token and cache on lock/logout).
  - **Test:** unauthenticated visit to `/containers/web/logs` redirects to `/login` with `from` state and returns to `/containers/web/logs` after passkey or password login; `PrivacyCover` renders an opaque cover when hidden; lock wipes TanStack Query cache and clears RAM token; a11y and coverage gates pass.

## 4. E2E, docs and verification

- [x] **4.1** Update `e2e/helpers/admin.ts` (`useSession` and `withSessionRequest` store `{cookies, tabToken}`, attach `Authorization: Bearer` via `setExtraHTTPHeaders`, and call `/api/auth/keepalive`). Update `e2e/specs/flows/02-login.spec.ts` and add `e2e/specs/flows/16-session-lock.spec.ts` (new tab requires unlock while Tab 1 stays logged in, page reload locks and passkey unlock restores target route, 5-minute idle/aged session locks open page and drops SSE, continuous activity keeps session alive, authenticated log/config downloads work).
- [x] **4.2** Update `README.md` (security / session behavior), run `.devcontainer/check.sh`, mutation checks and `e2e/run.sh`.
