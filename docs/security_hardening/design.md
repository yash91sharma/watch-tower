# Design: Security Hardening (Argon2id, AES-256-GCM, Step-Up Auth)

## Goal

Increase the offline cracking cost of admin password hashes and database secrets, and require fresh identity confirmation before sensitive security changes in long-lived sessions.

## Decisions

| # | Topic | Choice |
|---|---|---|
| D1 | Password hashing | Upgrade Argon2id in `wt/auth/password.py` from `19 MiB, t=2, p=1` to `64 MiB, t=3, p=1`. Rehash older hashes transparently in `wt/api/auth.py` after a valid password + TOTP login or step-up check. |
| D2 | DB encryption at rest | Upgrade `wt/crypto.py` to `enc:v3:`: Argon2id (`64 MiB, t=3, p=1`, cached per key) key derivation + AES-256-GCM with a random 12-byte nonce and `aad=b"enc:v3"`. Keep `enc:v1:` and `enc:v2:` decoders for backwards compatibility, and upgrade older rows at startup in `reseal_secrets()`. |
| D3 | Step-up session state | Add non-null `verified_at` (`UTCDateTime`) to `AuthSession` (`session` table) in Alembic revision `0010`. Backfill existing rows from `created`. `create_session()` sets `verified_at = now`. |
| D4 | Step-up enforcement | `STEP_UP_WINDOW = 5 minutes`. `require_recent_auth` checks `session.verified_at + STEP_UP_WINDOW > now` and returns `403` with `X-WT-Reauth-Required: true` when expired. Applied to `POST /api/passkeys/begin`, `POST /api/passkeys/finish`, `DELETE /api/passkeys/{id}`, `POST /api/mcp-tokens`, and `PATCH /api/mcp-tokens/{id}`. `DELETE /api/mcp-tokens/{id}` stays immediate for emergency revocation. |
| D5 | Re-authentication API | Add protected routes `POST /api/auth/reauth/password`, `POST /api/auth/reauth/passkey/begin`, and `POST /api/auth/reauth/passkey/finish`. Passkey re-auth uses a separate `"reauth"` pool in `PasskeyChallenges`. Wrong confirmation credentials return `403` (not `401`) so the active tab stays logged in and shows the error inside the dialog. |
| D6 | Frontend dialog | `ApiError.reauthRequired` detects `403` + `X-WT-Reauth-Required: true`. `ReauthDialog` + `useStepUpAction` open a Radix modal dialog with passkey and Password + TOTP confirmation, then retry the pending action automatically. |
