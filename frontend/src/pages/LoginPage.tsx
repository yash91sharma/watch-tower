// Login with a passkey (automatic on opted-in devices or one tap) or with the password and a TOTP code.
// After the login, the auth guard opens the app.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useLocation } from "react-router";

import { api, unwrap } from "@/api/client";
import { authStateQuery } from "@/api/queries";
import { AuthCard } from "@/components/shell/AuthCard";
import { type Credentials, LoginForm } from "@/components/shell/LoginForm";
import { Button } from "@/components/ui/button";
import { CheckboxField } from "@/components/ui/Field";
import { usePageTitle } from "@/lib/pageTitle";
import { isAutoPasskeyEnabled, setAutoPasskeyEnabled, useAutoPasskey } from "@/lib/passkeyDevice";
import { usePasskeyLogin } from "@/lib/passkeyLogin";
import { usePasskeySupported } from "@/lib/passkeys";
import { readLoginState, saveLogin } from "@/lib/session";

export function LoginPage() {
  usePageTitle("Log in");
  const queryClient = useQueryClient();
  const { skipAutoPasskey } = readLoginState(useLocation().state);
  const authState = useQuery(authStateQuery);
  const passkeySupported = usePasskeySupported();
  const [autoPasskey, setAutoPasskey] = useAutoPasskey();
  // A change of the checkbox does not start the prompt.
  const [autoOnLoad] = useState(isAutoPasskeyEnabled);

  const showPasskey = Boolean(authState.data?.has_passkeys && passkeySupported);
  const passkey = usePasskeyLogin(showPasskey && autoOnLoad && !skipAutoPasskey);
  const login = useMutation({
    mutationFn: async (body: Credentials) => unwrap(await api.POST("/api/auth/login", { body })),
    onSuccess: (result) => {
      setAutoPasskeyEnabled(false);
      saveLogin(queryClient, result);
    },
  });
  const busy = login.isPending || passkey.busy;

  return (
    <AuthCard title="Log in">
      <LoginForm
        showPasskey={showPasskey}
        passkeyOption={
          <CheckboxField
            label="Use a passkey automatically on this device"
            checked={autoPasskey}
            onChange={setAutoPasskey}
            labelClassName="text-xs text-muted-foreground"
          />
        }
        busy={busy}
        error={passkey.error ?? login.error}
        onPasskey={() => {
          login.reset();
          passkey.start();
        }}
        onSubmitStart={passkey.cancel}
        onSubmit={login.mutate}
      >
        <Button type="submit" variant={showPasskey ? "outline" : "default"} disabled={busy}>
          Log in
        </Button>
      </LoginForm>
    </AuthCard>
  );
}
