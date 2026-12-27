# Design: Web Push notifications

## Goal

WT sends end-to-end encrypted Web Push notifications to browsers and to the Android PWA, and lets scripts send notifications through the same push path. Web Push replaces ntfy.

### Scope
 - Remove ntfy: `wt/notify/ntfy.py`, `POST /api/settings/ntfy-test`, `Settings.ntfy_url`, `Settings.ntfy_topic`, `Settings.public_url`, `WT_NTFY_TOKEN` and the `ntfy` E2E service.
 - Generate one P-256 VAPID keypair and keep it in SQLite (private key encrypted at rest when `WT_SECRET_KEY` is set).
 - Store device subscriptions in a `push_subscription` table (Alembic revision `0003`), encrypted at rest when `WT_SECRET_KEY` is set.
 - Send RFC 8030 + RFC 8291 (`aes128gcm`) + RFC 8292 (VAPID ES256) notifications from health events, update checks, the Settings test button, the CLI (`wt notify`) and the script API (`POST /api/push/send`).
 - Service Worker push and click handlers (`public/push-sw.js`) and an Android monochrome status-bar badge (`public/badge-96.png`).
 - Settings page **Notifications** section: enable or disable notifications on the current device, list subscribed devices, remove a device and send a test notification.

### Not in scope
 - ntfy, Firebase SDKs, email or third-party push relays.
 - Per-device topic filters (each subscribed device gets all WT notifications).

## Decisions

| # | Topic | Choice |
|---|---|---|
| D1 | Protocol and dependencies | RFC 8030 HTTP push, RFC 8291 `aes128gcm` encryption and RFC 8292 ES256 VAPID in `wt/notify/webpush.py`, built on `cryptography` and `httpx`. Zero new Python or npm dependencies. |
| D2 | VAPID keypair and `sub` | Generated on first read and saved in the `setting` table under key `"vapid"`. `sub` is `"https://github.com/yash91sharma/watch-tower"` (valid `https:` URI for Google FCM, Apple and Mozilla; leaks no private host or email). |
| D3 | Endpoint allowlist | Accept only `https://` endpoints on `fcm.googleapis.com`, `*.push.apple.com`, `updates.push.services.mozilla.com` and `*.notify.windows.com` whose host resolves to safe public IPs (`wt.net`). `WT_PUSH_TEST_URL` allows a fake HTTP(S) origin in tests only. |
| D4 | Encryption at rest | Extract Fernet `seal_secret` / `open_secret` into `wt/crypto.py`. Seal the VAPID private key and each subscription's `endpoint`, `p256dh` and `auth` when `WT_SECRET_KEY` is set. |
| D5 | Delivery and stale rows | Send to all subscriptions concurrently (max 10 at once). `2xx` = delivered. `404` or `410` = expired subscription; WT deletes that row. A temporary fault gets a retry: see `docs/push_queue/design.md`. |
| D6 | Android wake and TTL | All pushes send HTTP header `Urgency: high`, because each push shows a notification. With `Urgency: normal`, Android can keep the push in Doze until the phone wakes. `priority` sets only the inbox priority. All pushes set `TTL: 86400` (24 h). |
| D7 | Links in the PWA | Payloads carry a relative `path` (`/containers/<name>`, `/apps`, `/settings`, `/`). The Service Worker resolves `path` against `self.registration.scope`, focuses an open WT window or opens a new one. `Settings.public_url` is removed. |
| D8 | Script push paths | Host scripts run `docker exec wt wt notify ...` (no token needed). Remote or container scripts call `POST /api/push/send` with `Authorization: Bearer <WT_PUSH_TOKEN>`. |
| D9 | Admin reset | `wt reset-admin` deletes `push_subscription` rows along with `admin` and `session` rows, so no old device receives notifications after a reset. `wt revoke-sessions` deletes `session` rows only. |

## Design

### Data flow

```
health change / update check / Settings test / `wt notify` / POST /api/push/send
  '- Message(title, body, path, priority)
       '- notify/push.py: load VAPID key + push_subscription rows
            |- 0 rows -> return False (updates stay un-notified for later)
            '- for each row (up to 10 at once):
                 |- webpush.py: ECDH + HKDF + AES-128-GCM (aes128gcm) + ES256 VAPID JWT
                 |- httpx POST endpoint (TTL: 86400, Urgency: high)
                 |- 2xx -> delivered
                 '- 404 / 410 -> delete stale push_subscription row
Browser / Android WebAPK Service Worker (push-sw.js)
  |- push event -> decrypts natively -> showNotification(title, {body, icon, badge, data: {path}})
  '- notificationclick -> focus open WT window at `path`, or openWindow(`path`)
```

### Cryptography and wire format (`wt/notify/webpush.py`)

1. **VAPID (RFC 8292):**
   - Keypair: ECDSA `P-256` (`SECP256R1`). Public key is the 65-byte uncompressed X9.62 point (`0x04 || X || Y`), base64url without padding. Private key is the 32-byte scalar, base64url without padding.
   - JWT: header `{"typ":"JWT","alg":"ES256"}`, claims `{"aud":"<scheme>://<host>[:<port>]","exp":now+43200,"sub":"https://github.com/yash91sharma/watch-tower"}`, signed with ECDSA SHA-256 and converted from ASN.1 DER `(r, s)` to 64-byte IEEE P1363 (`r || s`).
   - Header: `Authorization: vapid t=<jwt>, k=<vapid_public_key>`.
2. **Payload encryption (RFC 8291 + RFC 8188 `aes128gcm`):**
   - Validate subscriber `p256dh` (65-byte uncompressed `P-256` point on curve) and `auth` (16 bytes).
   - Generate ephemeral `P-256` keypair (`as_private`, 65-byte `as_public`) and 16-byte random `salt`.
   - `ecdh_secret = as_private.exchange(ECDH(), ua_public)` (32 bytes).
   - `ikm = HKDF(SHA256, 32, salt=auth, info=b"WebPush: info\x00" + ua_public + as_public).derive(ecdh_secret)`.
   - `cek = HKDF(SHA256, 16, salt=salt, info=b"Content-Encoding: aes128gcm\x00").derive(ikm)`.
   - `nonce = HKDF(SHA256, 12, salt=salt, info=b"Content-Encoding: nonce\x00").derive(ikm)`.
   - `ciphertext = AESGCM(cek).encrypt(nonce, plaintext_utf8 + b"\x02", None)`.
   - Body: `salt (16B) || rs=4096 (4B big-endian) || idlen=65 (1B) || as_public (65B) || ciphertext`.
   - Headers: `Content-Type: application/octet-stream`, `Content-Encoding: aes128gcm`, `TTL: 86400`, `Urgency: high`.

### Endpoint validation

Push endpoints (for example Microsoft WNS `https://*.notify.windows.com/?token=...`) can include query strings, unlike base URLs in `parse_http_url`. A push endpoint is valid when:
 - Length is at most 2,048 characters, with no control characters, whitespace, credentials or `#fragment`.
 - In normal mode: scheme is `https`, hostname matches `fcm.googleapis.com`, `*.push.apple.com`, `updates.push.services.mozilla.com` or `*.notify.windows.com`, and `is_safe_outbound_url` passes on `<scheme>://<netloc>`.
 - When `WT_PUSH_TEST_URL` is set (tests only): `<scheme>://<netloc>` has the same origin as `WT_PUSH_TEST_URL`.

### Storage

 - `setting` row `"vapid"`: `{"public_key": "<b64url>", "private_key": "<plain or enc:v1:...>"}`. Not part of `Settings` or config export.
 - New table `push_subscription` (Alembic revision `0003`):
   - `id`: integer PK.
   - `endpoint_hash`: `str`, unique SHA-256 hex of the raw `endpoint` URL. Lets a re-subscribe update the existing row and lets the browser identify its own row without exposing raw `endpoint` URLs in `GET /api/push`.
   - `endpoint`: `str` (sealed when `WT_SECRET_KEY` is set).
   - `p256dh`: `str` (sealed when `WT_SECRET_KEY` is set).
   - `auth`: `str` (sealed when `WT_SECRET_KEY` is set).
   - `label`: `str` (`1..64` chars, trimmed, for example `"Pixel 10 Pro"`).
   - `created`: `UTCDateTime`.
 - Cap: at most `MAX_SUBSCRIPTIONS = 20` rows (returns `409` when full and the `endpoint_hash` is new).
 - Migration `0003` also deletes old `ntfy_url`, `ntfy_topic` and `public_url` rows from `setting`.

### API

Protected routes (`/api/push`, session cookie needed):

| Route | Action |
|---|---|
| `GET /api/push` | Gives `vapid_public_key` and `subscriptions` (`id`, `endpoint_hash`, `label`, `created`, oldest first). |
| `POST /api/push/subscriptions` | Body: `{endpoint, keys: {p256dh, auth}, label}`. Validates endpoint and keys, upserts on `endpoint_hash`, returns `201` with the `PushSubscriptionOut` item. |
| `DELETE /api/push/subscriptions/{id}` | Deletes the row (`204`, or `404` if not found). |
| `POST /api/push/test` | Sends the test message to all subscribed devices (`204`). `400` if there are no subscriptions; `502` if no push relay accepted the message. |

Script route (`/api/push/send`, public router, Bearer token needed):

| Route | Action |
|---|---|
| `POST /api/push/send` | Checks `Authorization: Bearer <WT_PUSH_TOKEN>` with `hmac.compare_digest` (`401` if `WT_PUSH_TOKEN` is unset or does not match). Body: `{title, body, priority="default", path="/"}`. Validates `title` (`1..120`), `body` (`1..500`) and `path` (starts with `/`, not `//`, max `200`). Returns `204` on delivery, `202` if WT will try again, `409` if no device is subscribed, `502` on a permanent fault. |

Settings API (`/api/settings`):
 - `Settings` keeps `check_interval_hours`, `restart_count`, `restart_window_minutes`, `llm_url`, `llm_model`, `metrics_interval_seconds`.
 - `SecretState` has `github_token`, `push_token`, `llm_api_key`.
 - `POST /api/settings/ntfy-test` is removed.

### CLI (`wt/cli.py`)

```sh
docker exec wt wt notify --title "Backup failed" --body "restic exit 1" [--priority high] [--path /]
```

Opens `wt.db`, sends the message to all subscribed devices, prints the result and exits `0` when delivered or `1` when no device is subscribed or all deliveries fail.

### Frontend and PWA

 - `pwa.config.ts`: add `importScripts: ["/push-sw.js"]` to `workbox`.
 - `public/push-sw.js`:
   - `push`: parses JSON `{title, body, path}`, calls `showNotification(title, {body, icon: "/pwa-192.png", badge: "/badge-96.png", data: {path}})`.
   - `notificationclick`: closes the notification, validates `path`, focuses an open WT window navigated to `path` or calls `clients.openWindow(path)`.
 - `public/badge-96.png`: 96x96 white-on-transparent silhouette of the WT icon for the Android status bar.
 - **Settings page**:
   - Form fields remove `ntfy URL`, `ntfy topic`, `WT URL` and the old form test button.
   - New **Notifications** section (between the Settings form and Secrets):
     - Checks browser support (`serviceWorker`, `PushManager`, `Notification`) and current `pushManager.getSubscription()`.
     - Computes `SHA-256(subscription.endpoint)` in Web Crypto to mark **This device** in the list.
     - When this device is not subscribed: a `Device name` input (prefilled from platform, for example `"Android"` or `"macOS"`) and an **Enable on this device** button. Shows a clear message if browser permission is `"denied"` or if Web Push is unsupported (for example an non-installed iOS tab).
     - Subscribed devices list: each row shows `label`, **This device** badge when matched, relative creation time and a **Remove** button (also calls `subscription.unsubscribe()` locally when removing this device).
     - **Send test notification** button (enabled when at least 1 device is subscribed).
   - **Secrets** section replaces `ntfy token` with `Push token`.

### Env vars

 - Remove: `WT_NTFY_TOKEN` (and `WT_NTFY_TOKEN_FILE`).
 - Add: `WT_PUSH_TOKEN` (and `WT_PUSH_TOKEN_FILE`) — secret token for `POST /api/push/send`.
 - Add (tests only, not in `.env.example`): `WT_PUSH_TEST_URL`.
