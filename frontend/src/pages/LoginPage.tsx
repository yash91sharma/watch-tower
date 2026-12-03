// Login with a passkey (one tap) or with the password and a TOTP code.
// After the login, the auth guard opens the app.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type SubmitEvent } from "react";

import { authStateQuery } from "@/api/queries";
import { api, ApiError, unwrap } from "@/api/client";
import { AuthCard } from "@/components/AuthCard";
import { Field, isTotpCode, TOTP_CODE_ERROR, TotpCodeField } from "@/components/Field";
import { FormError } from "@/components/FormError";
import { Button } from "@/components/ui/button";
import {
  getBrowserPasskey,
  PasskeyCancelledError,
  signalUnknownPasskey,
  usePasskeySupported,
} from "@/lib/passkeys";
import { usePageTitle } from "@/lib/pageTitle";
import { setTabToken } from "@/lib/sessionLock";
import { plural } from "@/lib/utils";

/** The error text. After the login limit (429), the wait time from Retry-After. */
function loginError(error: Error | null): Error | string | null {
  if (error instanceof PasskeyCancelledError) return null;
  if (error instanceof ApiError && error.status === 429 && error.retryAfter !== null) {
    const minutes = Math.ceil(error.retryAfter / 60);
    return `Too many failed attempts. Try again in ${plural(minutes, "minute", "minutes")}.`;
  }
  return error;
}

export function LoginPage() {
  usePageTitle("Log in");
  const queryClient = useQueryClient();
  const authState = useQuery(authStateQuery);
  const passkeySupported = usePasskeySupported();
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [badCode, setBadCode] = useState(false);

  const showPasskey = Boolean(authState.data?.has_passkeys && passkeySupported);

  const login = useMutation({
    mutationFn: async () =>
      unwrap(await api.POST("/api/auth/login", { body: { password, totp_code: code } })),
    onSuccess: ({ tab_token, ...state }) => {
      setTabToken(tab_token);
      queryClient.setQueryData(authStateQuery.queryKey, state);
    },
  });

  const passkeyLogin = useMutation({
    mutationFn: async () => {
      const options = unwrap(await api.POST("/api/auth/passkey/begin"));
      const credential = await getBrowserPasskey(options);
      try {
        return unwrap(await api.POST("/api/auth/passkey/finish", { body: credential }));
      } catch (error) {
        if (error instanceof ApiError && error.status === 404) {
          await signalUnknownPasskey(options.rpId, credential.id);
        }
        throw error;
      }
    },
    onSuccess: ({ tab_token, ...state }) => {
      setTabToken(tab_token);
      queryClient.setQueryData(authStateQuery.queryKey, state);
    },
  });

  function onSubmit(event: SubmitEvent) {
    event.preventDefault();
    passkeyLogin.reset();
    const bad = !isTotpCode(code);
    setBadCode(bad);
    if (!bad) login.mutate();
  }

  const busy = login.isPending || passkeyLogin.isPending;
  const activeError = badCode ? TOTP_CODE_ERROR : loginError(passkeyLogin.error ?? login.error);

  return (
    <AuthCard title="Log in">
      {showPasskey && (
        <div className="space-y-4">
          <Button
            type="button"
            className="w-full"
            disabled={busy}
            onClick={() => {
              setBadCode(false);
              login.reset();
              passkeyLogin.mutate();
            }}
          >
            Use a passkey
          </Button>
          <div className="flex items-center gap-3 text-xs text-muted-foreground">
            <span className="h-px flex-1 bg-border" />
            <span>or use password and TOTP</span>
            <span className="h-px flex-1 bg-border" />
          </div>
        </div>
      )}
      <form className="space-y-4" onSubmit={onSubmit}>
        <Field
          label="Password"
          type="password"
          autoComplete="current-password"
          required
          value={password}
          onChange={(event) => {
            setPassword(event.target.value);
          }}
        />
        <TotpCodeField value={code} onChange={setCode} />
        <FormError error={activeError} />
        <Button type="submit" variant={showPasskey ? "outline" : "default"} disabled={busy}>
          Log in
        </Button>
      </form>
    </AuthCard>
  );
}
