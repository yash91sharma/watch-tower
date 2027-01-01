// The form that proves who the admin is: a passkey, or the password and a TOTP code. The Login page
// and the identity check of the settings (ReauthDialog) use it.
import { useState, type ReactNode, type SubmitEvent } from "react";

import { ApiError } from "@/api/client";
import { isTotpCode, TOTP_CODE_ERROR, TotpCodeField } from "@/components/shell/TotpCodeField";
import { Button } from "@/components/ui/button";
import { Field } from "@/components/ui/Field";
import { FormError } from "@/components/ui/FormError";
import { PasskeyCancelledError } from "@/lib/passkeys";
import { plural } from "@/lib/utils";

export interface Credentials {
  password: string;
  totp_code: string;
}

interface LoginFormProps {
  showPasskey: boolean;
  /** Shows under the passkey button. */
  passkeyOption?: ReactNode;
  busy: boolean;
  error: Error | null;
  onPasskey: () => void;
  /** Runs before the check of the code, also when the code is wrong: stop an open passkey prompt. */
  onSubmitStart: () => void;
  onSubmit: (credentials: Credentials) => void;
  /** The buttons of the form, with the submit button. */
  children: ReactNode;
}

/** The text for a login error. A cancelled passkey prompt is not an error. After the limit (429), the wait time. */
function errorToShow(error: Error | null): Error | string | null {
  if (error instanceof PasskeyCancelledError) return null;
  if (error instanceof ApiError && error.status === 429 && error.retryAfter !== null) {
    const minutes = Math.ceil(error.retryAfter / 60);
    return `Too many failed attempts. Try again in ${plural(minutes, "minute", "minutes")}.`;
  }
  return error;
}

export function LoginForm({
  showPasskey,
  passkeyOption,
  busy,
  error,
  onPasskey,
  onSubmitStart,
  onSubmit,
  children,
}: LoginFormProps) {
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [badCode, setBadCode] = useState(false);

  function submit(event: SubmitEvent) {
    event.preventDefault();
    onSubmitStart();
    const bad = !isTotpCode(code);
    setBadCode(bad);
    if (!bad) onSubmit({ password, totp_code: code });
  }

  return (
    <>
      {showPasskey && (
        <div className="space-y-4">
          <div className="space-y-2">
            <Button
              type="button"
              className="w-full"
              disabled={busy}
              onClick={() => {
                setBadCode(false);
                onPasskey();
              }}
            >
              Use a passkey
            </Button>
            {passkeyOption}
          </div>
          <div className="flex items-center gap-3 text-xs text-muted-foreground">
            <span className="h-px flex-1 bg-border" />
            <span>or use password and TOTP</span>
            <span className="h-px flex-1 bg-border" />
          </div>
        </div>
      )}
      <form className="space-y-4" onSubmit={submit}>
        <Field
          label="Password"
          type="password"
          autoComplete="current-password"
          required
          value={password}
          onChange={setPassword}
        />
        <TotpCodeField value={code} onChange={setCode} />
        <FormError error={badCode ? TOTP_CODE_ERROR : errorToShow(error)} />
        {children}
      </form>
    </>
  );
}
