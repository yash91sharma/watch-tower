# Design: Passkeys (WebAuthn / FIDO2)

## Goal

WT lets the admin log in with one tap through a passkey (WebAuthn / FIDO2) on the Pixel 10 Pro PWA and on desktop browsers. Password and TOTP stay as a fallback.

### Scope
 - Store admin passkeys in a `passkey` table and add `passkey_user_id` to `admin` (Alembic revision `0004`).
 - Build WebAuthn registration and login in `wt/auth/passkeys.py` with `webauthn` (`py_webauthn`).
 - Add public passkey login routes on `/api/auth` and protected management routes on `/api/passkeys`.
 - Update `wt reset-admin` to delete all passkeys. Keep passkeys on `wt revoke-sessions`.
 - Add a **Passkeys** section on the Settings page (`Passkeys.tsx`): add a passkey, list saved passkeys, remove a passkey and sync with password managers through the WebAuthn Signal API.
 - Update the Login page (`LoginPage.tsx`): show **Use a passkey** above the Password + TOTP form when passkeys exist for the current host.

### Not in scope
 - Multi-user accounts or user profile renames (WT has one admin).
 - Removing Password + TOTP setup or login.
 - Cloud attestation checks or AAGUID allowlists.

## Decisions

| # | Topic | Choice |
|---|---|---|
| D1 | Dependencies | Backend adds `webauthn` (`py_webauthn`). Frontend adds `webauthn-polyfills` for `parseCreationOptionsFromJSON`, `parseRequestOptionsFromJSON`, `toJSON` and `getClientCapabilities` fallbacks, and calls native browser WebAuthn APIs directly. |
| D2 | RP ID and Origin | Zero new env vars. Read `rp_id` and `origin` from the HTTP `Host` and `Origin` headers (Traefik forwards both). Allow `https://<domain>[:port]`, plus `http://localhost[:port]` for local dev. Reject IP addresses (`400`) and header mismatches (`400`). Store `rp_id` on each `Passkey` row and check it at login. |
| D3 | Discoverable keys and 2FA | Registration sets `residentKey="required"`, `userVerification="required"`, `attestation="none"` and omits `authenticatorAttachment` (supports platform passkeys and hardware security keys). Login sets `allowCredentials=[]` and `require_user_verification=True` so one-tap login keeps two-factor strength and exposes no credential IDs before login. |
| D4 | Challenge store | Keep challenges in memory on `AppContext` (TTL 5 minutes, 32 random bytes, atomic one-time pop). Use separate pools (max 16 each) for `"register"` and `"login"` so public login calls cannot evict an admin registration challenge or fill SQLite disk. |
| D5 | Login UI and fallback | `GET /api/auth/state` adds `has_passkeys: bool` (true when at least one passkey exists for the request `rp_id`). When `has_passkeys` is true and the browser supports WebAuthn, `LoginPage` shows **Use a passkey** above the Password + TOTP form. Devices that opt in (`wt.autoPasskey` in `localStorage`, enabled automatically after passkey add or login and cleared after Password + TOTP login) start `navigator.credentials.get()` once when `/login` is visible (skipped right after explicit **Log out**). Browsers that block auto-prompts fall back silently to the button and form. No background Conditional UI runs on page load because WT has no username input. |
| D6 | Rate limit | `POST /api/auth/passkey/begin` checks `LoginLimit` (`429` when blocked). Cancelling the browser dialog does not call `/finish`. `POST /api/auth/passkey/finish` runs under `auth_attempt(ctx)`; bad challenges, unknown credentials (`404`) and bad signatures (`401`) call `login_limit.failure()`. Valid login calls `login_limit.success()`. |
| D7 | Signal API sync | When supported (`try/catch` + `console.warn`), call `signalAllAcceptedCredentials` on Settings load and after passkey removal (using server `rp_id` and `user_id`), and call `signalUnknownCredential` when login `/finish` returns `404` or registration `/finish` fails after `credentials.create()`. |
| D8 | Admin reset vs session revoke | `wt reset-admin` deletes `Admin`, `AuthSession`, `PushSubscription` and `Passkey` rows. `wt revoke-sessions` deletes `AuthSession` rows only. |

## Design

### Data flow

```
Registration (Settings -> Passkeys, session cookie required):
  1. POST /api/passkeys/begin (Origin + Host)
       '- check <= 20 passkeys, create 32B challenge in register pool
       '- return PublicKeyCredentialCreationOptionsJSON (excludeCredentials for rp_id)
  2. Browser: PublicKeyCredential.parseCreationOptionsFromJSON -> navigator.credentials.create
  3. POST /api/passkeys/finish {label, credential}
       '- pop one-time register challenge, verify attestation + UV=1
       '- save Passkey row -> 201 PasskeyOut
       '- (if server check fails: browser calls signalUnknownCredential)

1-Tap Login (Login page, public):
  1. GET /api/auth/state (Host) -> {setup_required: false, logged_in: false, has_passkeys: true}
  2. Tap "Use a passkey" -> POST /api/auth/passkey/begin (Origin + Host)
       '- check LoginLimit + admin + has_passkeys(rp_id), create 32B challenge in login pool
       '- return PublicKeyCredentialRequestOptionsJSON (allowCredentials: [], UV: required)
  3. Browser: PublicKeyCredential.parseRequestOptionsFromJSON -> navigator.credentials.get
  4. POST /api/auth/passkey/finish (credential)
       '- auth_attempt + check LoginLimit + pop one-time login challenge
       '- load Passkey by credential_id (404 -> browser calls signalUnknownCredential)
       '- verify assertion + rp_id + origin + UV=1 + sign_count
       '- update sign_count + last_used, clear LoginLimit, set wt_session cookie -> AuthState
```

### Storage

 - `admin` table (Alembic revision `0004`):
   - Add `passkey_user_id`: `str` (22-char unpadded Base64URL from 16 random bytes). Created by `create_admin`. Backfilled for existing `admin` rows in migration `0004`.
 - New table `passkey` (Alembic revision `0004`):
   - `id`: integer PK.
   - `credential_id`: `str`, unique unpadded Base64URL credential ID.
   - `public_key`: `str`, unpadded Base64URL COSE public key bytes.
   - `sign_count`: `int`.
   - `rp_id`: `str` (domain name, lowercase).
   - `transports`: `list[str]` (`JSON`).
   - `backed_up`: `bool`.
   - `label`: `str` (`1..64` chars, trimmed).
   - `created`: `UTCDateTime`.
   - `last_used`: `UTCDateTime | None`.
 - Cap: at most `MAX_PASSKEYS = 20` rows (`409` when full).

### RP ID and Origin validation

 - `rp_id_from_host(host_header)`: parses `host[:port]`, rejects empty values, credentials, paths, IPv4/IPv6 literals and invalid DNS names, and returns the lowercase hostname.
 - `webauthn_origin(origin_header, host_header)`:
   - Parses `Origin` with `parse_http_url` (`wt.net`).
   - Checks `rp_id` from `Origin` is a valid domain name (not an IP address).
   - Checks `<hostname>[:<port>]` of `Origin` matches `Host` (using default port 443 for `https` and 80 for `http` when omitted).
   - Requires `scheme == "https"`, or `scheme == "http"` when `hostname == "localhost"`.
   - Returns `(rp_id, format_origin(parsed))`.

### API

Public routes (`/api/auth`):

| Route | Action |
|---|---|
| `GET /api/auth/state` | Returns `setup_required`, `logged_in` and `has_passkeys` (for the request `Host`). |
| `POST /api/auth/passkey/begin` | Checks `LoginLimit`, admin setup, `Origin`/`Host` and `has_passkeys(rp_id)`. Stores a login challenge and returns `PublicKeyCredentialRequestOptionsJSON`. |
| `POST /api/auth/passkey/finish` | Verifies the assertion, updates `sign_count` and `last_used`, sets `wt_session` and returns `AuthState`. Returns `404` when the credential does not exist, `401` when the challenge or signature is invalid, `429` when blocked. |

Protected routes (`/api/passkeys`, session cookie required):

| Route | Action |
|---|---|
| `GET /api/passkeys` | Returns `rp_id` (`null` on IP host), `user_id` (`admin.passkey_user_id`) and `passkeys` (`id`, `credential_id`, `label`, `rp_id`, `backed_up`, `created`, `last_used`, oldest first). |
| `POST /api/passkeys/begin` | Validates `Origin`/`Host`, checks `MAX_PASSKEYS = 20` (`409`), stores a registration challenge and returns `PublicKeyCredentialCreationOptionsJSON`. |
| `POST /api/passkeys/finish` | Body: `{label, credential}`. Verifies the attestation, saves the `Passkey` row and returns `201` with `PasskeyOut`. |
| `DELETE /api/passkeys/{passkey_id}` | Deletes the row (`204`, or `404` if not found). |

### CLI (`wt/cli.py`)

 - `wt reset-admin`: deletes `Admin`, `AuthSession`, `PushSubscription` and `Passkey` rows.
 - `wt revoke-sessions`: deletes `AuthSession` rows only. Passkeys stay valid.

### Frontend and PWA

 - `frontend/src/lib/passkeys.ts`: imports `webauthn-polyfills`, checks WebAuthn support, runs registration and login with native `PublicKeyCredential` methods, and calls `signalAllAcceptedCredentials` and `signalUnknownCredential` when present (`try/catch` + `console.warn`).
 - `frontend/src/components/Passkeys.tsx` on `SettingsPage`:
   - Shows `Passkey name` (prefilled from `defaultDeviceLabel()`) and **Add passkey** when supported and `rp_id` is present.
   - Lists saved passkeys with `label`, **Synced** badge when `backed_up` is true, `Added` time, `Last used` time (or `Never used`) and **Remove**.
   - Syncs accepted credential IDs for `rp_id` on load and after removal.
 - `frontend/src/pages/LoginPage.tsx`:
   - When `authState.has_passkeys` is true and WebAuthn is supported, shows **Use a passkey** and the per-device **Use a passkey automatically on this device** checkbox above the Password + TOTP form.
   - When `wt.autoPasskey` is enabled on the device (and the admin did not just click **Log out**), starts `navigator.credentials.get()` once while the tab is visible and aborts it on unmount or fallback submit.
   - Ignores user cancel and browser gesture blocks (`NotAllowedError`, `AbortError`). Calls `signalUnknownCredential` on `404`.
