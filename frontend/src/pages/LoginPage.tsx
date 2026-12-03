// Login with a passkey (automatic on opted-in devices or one tap) or with the password and a TOTP code.
// After the login, the auth guard opens the app.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState, type SubmitEvent } from "react";
import { useLocation } from "react-router";

import { authStateQuery } from "@/api/queries";
import { api, ApiError, unwrap } from "@/api/client";
import { AuthCard } from "@/components/AuthCard";
import { Field, isTotpCode, TOTP_CODE_ERROR, TotpCodeField } from "@/components/Field";
import { FormError } from "@/components/FormError";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import {
  getBrowserPasskey,
  isAutoPasskeyEnabled,
  PasskeyCancelledError,
  setAutoPasskeyEnabled,
  signalUnknownPasskey,
  usePasskeySupported,
} from "@/lib/passkeys";
import { usePageTitle } from "@/lib/pageTitle";
import { consumeManualLogout, setTabToken } from "@/lib/sessionLock";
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
  const location = useLocation();
  const autoPasskeyId = useId();
  const authState = useQuery(authStateQuery);
  const passkeySupported = usePasskeySupported();
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [badCode, setBadCode] = useState(false);
  const [autoPasskey, setAutoPasskey] = useState(() => isAutoPasskeyEnabled());
  const [autoOnLoad] = useState(() => isAutoPasskeyEnabled());
  const [manualPasskey, setManualPasskey] = useState(false);
  const passkeyAbortRef = useRef<AbortController | null>(null);
  const autoAttemptedRef = useRef(false);

  const showPasskey = Boolean(authState.data?.has_passkeys && passkeySupported);
  const skipAutoPasskey = Boolean((location.state as { skipAutoPasskey?: unknown } | null)?.skipAutoPasskey);

  const login = useMutation({
    mutationFn: async () =>
      unwrap(await api.POST("/api/auth/login", { body: { password, totp_code: code } })),
    onSuccess: ({ tab_token, ...state }) => {
      setAutoPasskeyEnabled(false);
      setTabToken(tab_token);
      queryClient.setQueryData(authStateQuery.queryKey, state);
    },
  });

  const passkeyLogin = useMutation({
    mutationFn: async () => {
      passkeyAbortRef.current?.abort();
      const controller = new AbortController();
      passkeyAbortRef.current = controller;
      try {
        const options = unwrap(await api.POST("/api/auth/passkey/begin"));
        if (controller.signal.aborted) {
          throw new PasskeyCancelledError();
        }
        const credential = await getBrowserPasskey(options, controller.signal);
        try {
          return unwrap(await api.POST("/api/auth/passkey/finish", { body: credential }));
        } catch (error) {
          if (error instanceof ApiError && error.status === 404) {
            await signalUnknownPasskey(options.rpId, credential.id);
          }
          throw error;
        }
      } finally {
        if (passkeyAbortRef.current === controller) {
          passkeyAbortRef.current = null;
        }
      }
    },
    onSuccess: ({ tab_token, ...state }) => {
      setAutoPasskeyEnabled(true);
      setTabToken(tab_token);
      queryClient.setQueryData(authStateQuery.queryKey, state);
    },
    onSettled: () => {
      setManualPasskey(false);
    },
  });

  const { mutate: startPasskeyLogin } = passkeyLogin;

  // Clear any leftover manual-logout flag when the Login page opens directly from Layout.
  useEffect(() => {
    consumeManualLogout();
  }, []);

  // Abort any open passkey prompt when leaving the Login page.
  useEffect(() => {
    return () => {
      passkeyAbortRef.current?.abort();
    };
  }, []);

  // Start the passkey prompt once when the Login page is visible and auto-passkey is on for this device.
  useEffect(() => {
    if (!showPasskey || !autoOnLoad || skipAutoPasskey || autoAttemptedRef.current) return;

    let startedHere = false;
    function triggerOnce(): boolean {
      if (autoAttemptedRef.current || document.hidden) return false;
      autoAttemptedRef.current = true;
      startedHere = true;
      startPasskeyLogin();
      return true;
    }

    if (!triggerOnce()) {
      document.addEventListener("visibilitychange", triggerOnce);
    }
    return () => {
      document.removeEventListener("visibilitychange", triggerOnce);
      // If cleanup aborts an unfinished auto-prompt (for example in React StrictMode), allow retry on remount.
      if (startedHere && passkeyAbortRef.current) {
        passkeyAbortRef.current.abort();
        autoAttemptedRef.current = false;
      }
    };
  }, [showPasskey, autoOnLoad, skipAutoPasskey, startPasskeyLogin]);

  function onSubmit(event: SubmitEvent) {
    event.preventDefault();
    passkeyAbortRef.current?.abort();
    passkeyLogin.reset();
    const bad = !isTotpCode(code);
    setBadCode(bad);
    if (!bad) login.mutate();
  }

  const busy = login.isPending || (passkeyLogin.isPending && manualPasskey);
  const activeError = badCode ? TOTP_CODE_ERROR : loginError(passkeyLogin.error ?? login.error);

  return (
    <AuthCard title="Log in">
      {showPasskey && (
        <div className="space-y-4">
          <div className="space-y-2">
            <Button
              type="button"
              className="w-full"
              disabled={busy}
              onClick={() => {
                setBadCode(false);
                login.reset();
                setManualPasskey(true);
                passkeyLogin.mutate();
              }}
            >
              Use a passkey
            </Button>
            <div className="flex items-center gap-2">
              <input
                id={autoPasskeyId}
                type="checkbox"
                className="size-4 accent-primary"
                checked={autoPasskey}
                onChange={(event) => {
                  const next = event.target.checked;
                  setAutoPasskeyEnabled(next);
                  setAutoPasskey(next);
                }}
              />
              <Label htmlFor={autoPasskeyId} className="text-xs font-normal text-muted-foreground">
                Use a passkey automatically on this device
              </Label>
            </div>
          </div>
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
