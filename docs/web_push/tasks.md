# Tasks: Web Push notifications

Design: `design.md` (this folder). Do the sections in sequence, and the tasks in a section in sequence.

Rules:
 - TDD: write the failing test (**Test**) first. Then write the code.
 - A task is done when its tests and `.devcontainer/check.sh` pass in `wt_dev`. One commit per task: "<summary> (task M.N)".
 - Run all tools in `wt_dev`. Name test containers `wt_test_<suffix>`.
 - Thin frontend: the backend makes all decisions and validation.

## 1. Backend: crypto, storage and sender

- [x] **1.1** Extract `seal_secret`, `open_secret` and `SecretKeyError` into `wt/crypto.py` (`wt/auth/totp.py` uses it and keeps `TotpKeyError` as a subclass or alias for callers).
  - **Test:** round-trip with and without a key, legacy plaintext pass-through, wrong key and missing key on an `enc:v1:` value raise `SecretKeyError`.
- [x] **1.2** Update `Env` and `Settings` in `wt/config.py`, `.env.example` and `.env.dev.example`: remove `ntfy_token`, `ntfy_url`, `ntfy_topic` and `public_url`; add `push_token` (`SECRET_FIELDS` / `UI_SECRET_FIELDS`) and `push_test_url: str | None = None`.
  - **Test:** `Env` reads `WT_PUSH_TOKEN` and `WT_PUSH_TOKEN_FILE`, rejects both set at once, validates `WT_PUSH_TEST_URL` as an HTTP(S) URL. `Settings` export/import has the 6 remaining fields. Old `ntfy_*` / `public_url` rows in `setting` are ignored by `load_settings`.
- [x] **1.3** Add `PushSubscription` table in `wt/db/models.py` and Alembic migration `0003_web_push.py` (creates `push_subscription` with unique `endpoint_hash`; deletes `ntfy_url`, `ntfy_topic` and `public_url` rows from `setting`). Update `reset_admin` in `wt/auth/reset.py` to delete `PushSubscription` rows (`revoke_sessions` keeps them).
  - **Test:** upgrade from `0001`, `0002` and the SQL dumps (`0.0.0.sql`, `0.5.0.sql`). Legacy `ntfy_*` setting rows are gone after upgrade. `alembic check` finds no drift. Duplicate `endpoint_hash` fails. `reset_admin` deletes subscriptions; `revoke_sessions` keeps them.
- [x] **1.4** `wt/notify/webpush.py`: pure functions for VAPID keypair generation, ES256 VAPID `Authorization` header, `p256dh`/`auth` decoding and validation, RFC 8291 `aes128gcm` encryption (plus decrypt helper for tests/E2E fake), and push endpoint validation (allowlist + `wt.net` safe IP check + `push_test_url` override, allowing query strings).
  - **Test:** encrypt then decrypt round-trips UTF-8 JSON; VAPID JWT signature verifies with the public key and has `aud`, `exp` and `sub`; invalid curve points, bad lengths, HTTP endpoints, unlisted hosts, loopback IPs and `#fragment` URLs fail; WNS `?token=` URLs and `push_test_url` origins pass.
- [x] **1.5** `wt/notify/push.py`: get-or-create sealed `"vapid"` setting, CRUD for `PushSubscription` (seal `endpoint`, `p256dh`, `auth` with `WT_SECRET_KEY`; upsert on `endpoint_hash`; enforce `MAX_SUBSCRIPTIONS = 20`), and async `send_all` over `httpx` (`TTL: 86400`, `Urgency` from priority, max 10 concurrent calls, delete `404`/`410` rows).
  - **Test (`respx`):** first call creates and seals VAPID key, second reuses it; `201` returns `True`; `404` and `410` delete stale rows while another `201` still returns `True`; `500`/timeout keeps rows and returns `False`; 0 rows makes no HTTP calls and returns `False`.
- [x] **1.6** Switch notifications to Web Push: replace `click` and `tags` with `path` on `Message` in `wt/notify/messages.py` (`test_message` replaces `ntfy_test_message`), update `wt/notify/health.py`, `wt/notify/updates.py` and `wt/main.py`, and delete `wt/notify/ntfy.py` and `tests/unit/notify/test_ntfy.py`.
  - **Test:** health and update notifications send encrypted pushes with the expected `title`, `body`, `path` and `Urgency`; `notified_at` is set only when `send_all` returns `True`; 0 subscriptions logs no warning on health events.

## 2. Backend: API and CLI

- [x] **2.1** Update `wt/api/settings.py`: replace `ntfy_token` with `push_token` in `SecretState` and remove `POST /api/settings/ntfy-test`.
  - **Test:** `GET /api/settings` and `PUT /api/settings` reflect `push_token` and the updated `Settings`.
- [x] **2.2** Add protected `/api/push` router (`wt/api/push.py` mounted in `wt/api/__init__.py`): `GET /api/push`, `POST /api/push/subscriptions`, `DELETE /api/push/subscriptions/{id}` and `POST /api/push/test`.
  - **Test:** requires session; subscribe validates inputs, upserts on `endpoint_hash` and enforces the 20-device limit (`409`); list never exposes raw `endpoint` or keys; delete returns `204` or `404`; test returns `400` with 0 devices, `204` on delivery and `502` on relay failure.
- [x] **2.3** Add script push paths: `POST /api/push/send` (public router, `Authorization: Bearer <WT_PUSH_TOKEN>` checked with `hmac.compare_digest`) and `wt notify` subcommand in `wt/cli.py`. Run `pnpm gen:api`.
  - **Test:** `/api/push/send` returns `401` when `WT_PUSH_TOKEN` is unset or wrong, `422` on bad `path`/empty text, `409` with 0 devices, `204` on delivery, `502` on failure. `wt notify` CLI exits `0` on delivery and `1` on 0 devices or failure. OpenAPI and Schemathesis contract tests pass.

## 3. Frontend and PWA

- [x] **3.1** Service Worker push support: pure handler module `frontend/src/lib/pushSw.ts` (tested in Vitest), `frontend/public/push-sw.js`, monochrome `frontend/public/badge-96.png`, and `workbox.importScripts: ["/push-sw.js"]` in `frontend/pwa.config.ts`.
  - **Test:** `push` shows a notification with `icon`, `badge` and `data.path`; malformed `path` (`https://evil`, `//evil`) falls back to `"/"`; `notificationclick` focuses an open client or opens a new window.
- [x] **3.2** Browser push helper `frontend/src/lib/push.ts`: support check, base64url key conversion, `SHA-256` hex `endpoint_hash`, default device label, subscribe and unsubscribe helpers.
  - **Test:** unsupported browser state, base64url decoding, `endpoint_hash` matches backend SHA-256 hex, subscribe and unsubscribe flows with mocked `ServiceWorkerRegistration` / `PushManager`.
- [x] **3.3** Update `SettingsPage.tsx` and add `components/Notifications.tsx`: remove `ntfy_url`, `ntfy_topic`, `public_url` and the old test button; show `Push token` in Secrets; render the **Notifications** section (enable/disable on this device, permission-denied and unsupported states, device list with **This device** badge and **Remove**, **Send test notification**).
  - **Test:** form saves updated settings; enabling subscribes and posts to `/api/push/subscriptions`; matching `endpoint_hash` shows **This device**; removing this device also unsubscribes in the browser; test button shows status or error; 99% line / 97% branch coverage gate passes.

## 4. E2E and checks

- [x] **4.1** Replace `ntfy` in `e2e/compose.test.yaml` with `e2e/fakes/push/app.py` (`WT_PUSH_TEST_URL: http://push:8000` and `WT_PUSH_TOKEN` on `wt`). The fake verifies the VAPID ES256 JWT, decrypts the `aes128gcm` body into JSON, and serves `/_control/messages`, `/_control/mode` (`good`, `gone`, `error`) and `/_control/reset`.
- [x] **4.2** Update E2E specs (`05-check-now`, `06-two-updates`, `10-settings`, replace `13-ntfy-test` with `13-push` covering device subscribe/remove, test push, `410` auto-cleanup and `POST /api/push/send`), plus a11y checks and `mutmut` on `wt/notify/`.
- [ ] **4.3** Verify on Pixel 10 Pro PWA: install PWA, enable notifications on Settings, verify screen-off delivery (`Urgency: high`), tap notification to open container page, and send a push from `docker exec wt wt notify` and `curl /api/push/send`.

## 5. Docs and DB fixture

- [x] **5.1** Update `README.md` and `compose.yaml` comments: remove ntfy docs, document Web Push on Web and Android PWA, `WT_PUSH_TOKEN`, `wt notify` and `curl` usage.
- [x] **5.2** Add the new release SQL dump in `backend/tests/fixtures/db/` with fake `vapid` and `push_subscription` rows (no real keys).
