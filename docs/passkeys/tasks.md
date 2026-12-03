# Tasks: Passkeys (WebAuthn / FIDO2)

Design: `design.md` (this folder). Do the sections in sequence, and the tasks in a section in sequence.

Rules:
 - TDD: write the failing test (**Test**) first. Then write the code.
 - Run all tools in `wt_dev`. Name test containers `wt_test_<suffix>`.
 - Thin frontend: the backend makes all decisions and validation.

## 1. Backend: storage and WebAuthn core

- [x] **1.1** Add `Passkey` table and `Admin.passkey_user_id` in `wt/db/models.py`, Alembic migration `0004_passkeys.py`, `create_admin` user handle generation and `reset_admin` passkey deletion in `wt/auth/admin.py`.
  - **Test:** upgrade from `0001`, `0002`, `0003` and the SQL dumps (`0.0.0.sql`, `0.5.0.sql`, `0.7.0.sql`). `alembic check` finds no drift. Downgrade removes `passkey` and `passkey_user_id`. Duplicate `credential_id` fails. `create_admin` sets a valid Base64URL `passkey_user_id`. `reset_admin` deletes passkeys; `revoke_sessions` keeps them.
- [x] **1.2** Add `wt/auth/passkeys.py`: `rp_id_from_host` and `webauthn_origin`, thread-safe `PasskeyChallenges` store (separate register/login pools, 5-minute TTL, one-time pop), DB CRUD (`MAX_PASSKEYS = 20`, atomic `sign_count` update), and WebAuthn registration and authentication helpers (`userVerification="required"`).
  - **Test:** valid HTTPS domains and `http://localhost:5173` pass; IP literals, `http` on non-localhost and `Origin`/`Host` mismatches fail; challenges expire, burn on first pop and isolate register vs login pools; registration and authentication verify real P-256 attestations and assertions, enforce `UV=1`, enforce `MAX_PASSKEYS = 20`, reject duplicate `credential_id` and reject replayed non-zero `sign_count`.

## 2. Backend: API and CLI

- [x] **2.1** Update `wt/context.py`, `wt/api/auth.py` and `wt/cli.py`: add `passkey_challenges` to `AppContext`, add `has_passkeys` to `GET /api/auth/state`, add `POST /api/auth/passkey/begin` and `POST /api/auth/passkey/finish`, and update `wt reset-admin` help text.
  - **Test:** `has_passkeys` reflects saved keys for the request host; passkey login sets `wt_session` and clears `LoginLimit`; unknown credential returns `404` and counts toward `LoginLimit`; expired/bad challenge or bad signature returns `401` and counts toward `LoginLimit`; 5 failures return `429` with `Retry-After`; `wt reset-admin` deletes passkeys and `wt revoke-sessions` keeps passkey login working.
- [x] **2.2** Add protected `/api/passkeys` router (`wt/api/passkeys.py` mounted in `wt/api/__init__.py`): `GET /api/passkeys`, `POST /api/passkeys/begin`, `POST /api/passkeys/finish` and `DELETE /api/passkeys/{passkey_id}`. Run `pnpm gen:api`.
  - **Test:** requires session; `GET /api/passkeys` returns `rp_id` (`None` on IP host), `user_id` and ordered items without `public_key`; `begin` includes `excludeCredentials` and enforces `MAX_PASSKEYS = 20` (`409`); `finish` saves and returns `201`; `delete` returns `204` or `404`; OpenAPI and Schemathesis contract tests pass.

## 3. Frontend and PWA

- [x] **3.1** Add `frontend/src/lib/passkeys.ts`: `webauthn-polyfills` import, WebAuthn support check, `createPasskey` and `getPasskey` wrappers, and Signal API helpers (`syncAcceptedPasskeys`, `signalUnknownPasskey`) with Base64URL validation and `console.warn` error handling.
  - **Test:** unsupported browser detection, registration and login ceremonies, error mapping (`InvalidStateError`, `SecurityError`, `NotAllowedError`, `AbortError`), Signal API sync and non-fatal warning fallback.
- [x] **3.2** Add `frontend/src/components/Passkeys.tsx` and render it on `SettingsPage.tsx`; update `LoginPage.tsx` with **Use a passkey** when `has_passkeys` is true.
  - **Test:** Settings adds, lists (`Synced` badge, `Added`, `Last used` / `Never used`) and removes passkeys, syncs accepted IDs, and handles IP-host / unsupported / duplicate states; Login hides the passkey button when `has_passkeys` is false, logs in with one click when true, ignores cancel, signals unknown credential on `404`, formats `429` wait time, and keeps Password + TOTP working; a11y and coverage gates pass.

## 4. E2E, docs and DB fixture

- [x] **4.1** Add E2E passkey flow (`e2e/specs/flows/15-passkeys.spec.ts`) with Chromium CDP virtual authenticator (register on Settings, logout, 1-tap passkey login, `wt revoke-sessions` keeps passkey, remove passkey), update `11-cli-reset.spec.ts` to check passkey deletion on `wt reset-admin`, and update Settings visual baselines.
- [x] **4.2** Update `README.md` and add SQL fixture dump update if needed; run `.devcontainer/check.sh`, mutation checks and `e2e/run.sh`.
