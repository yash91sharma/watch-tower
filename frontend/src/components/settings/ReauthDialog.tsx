// The identity check before a sensitive change (passkeys and MCP tokens).
import { useMutation, useQuery } from "@tanstack/react-query";
import { Dialog } from "radix-ui";
import { useState } from "react";

import { api, ApiError, unwrap } from "@/api/client";
import { authStateQuery } from "@/api/queries";
import { LoginForm, type Credentials } from "@/components/shell/LoginForm";
import { Button } from "@/components/ui/button";
import { DialogPanel } from "@/components/ui/DialogPanel";
import { signInWithPasskey, usePasskeySupported } from "@/lib/passkeys";

interface ReauthDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onConfirmed: () => void;
}

/** The part of a mutation that a retry needs. */
interface Retryable<Variables> {
  mutate: (variables: Variables) => void;
  reset: () => void;
}

/** Opens ReauthDialog when WT asks for an identity check, and tries the change again after it. */
export function useStepUpAction() {
  const [retry, setRetry] = useState<(() => void) | null>(null);

  return {
    /** The `onError` of a mutation that can need an identity check. Other errors stay in the mutation. */
    onError: <Variables,>(error: Error, variables: Variables, mutation: Retryable<Variables>) => {
      if (!(error instanceof ApiError && error.reauthRequired)) return;
      setRetry(() => () => {
        mutation.mutate(variables);
      });
      mutation.reset();
    },
    dialogProps: {
      open: retry !== null,
      onOpenChange: (open: boolean) => {
        if (!open) setRetry(null);
      },
      onConfirmed: () => {
        setRetry(null);
        retry?.();
      },
    } satisfies ReauthDialogProps,
  };
}

export function ReauthDialog({ open, onOpenChange, onConfirmed }: ReauthDialogProps) {
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      {open && (
        <DialogPanel
          title="Confirm your identity"
          description="Confirm who you are before changing security settings."
          className="w-[min(26rem,calc(100vw-2rem))]"
        >
          <ReauthForm onConfirmed={onConfirmed} />
        </DialogPanel>
      )}
    </Dialog.Root>
  );
}

function ReauthForm({ onConfirmed }: { onConfirmed: () => void }) {
  const { data: authState } = useQuery(authStateQuery);
  const passkeySupported = usePasskeySupported();

  // `onConfirmed` is an option of each `mutate` call, not of useMutation: then it does not run after the dialog
  // closes, so a change that the admin cancelled does not run.
  const withPassword = useMutation({
    mutationFn: async (body: Credentials) => unwrap(await api.POST("/api/auth/reauth/password", { body })),
  });
  const withPasskey = useMutation({
    mutationFn: async () => {
      const options = unwrap(await api.POST("/api/auth/reauth/passkey/begin"));
      return signInWithPasskey(options, async (credential) =>
        unwrap(await api.POST("/api/auth/reauth/passkey/finish", { body: credential })),
      );
    },
  });
  const busy = withPassword.isPending || withPasskey.isPending;

  return (
    <LoginForm
      showPasskey={Boolean(authState?.has_passkeys && passkeySupported)}
      busy={busy}
      error={withPasskey.error ?? withPassword.error}
      onPasskey={() => {
        withPassword.reset();
        withPasskey.mutate(undefined, { onSuccess: onConfirmed });
      }}
      onSubmitStart={withPasskey.reset}
      onSubmit={(body) => {
        withPassword.mutate(body, { onSuccess: onConfirmed });
      }}
    >
      <div className="flex justify-end gap-2">
        <Dialog.Close asChild>
          <Button type="button" variant="outline" disabled={busy}>
            Cancel
          </Button>
        </Dialog.Close>
        <Button type="submit" disabled={busy}>
          Confirm
        </Button>
      </div>
    </LoginForm>
  );
}
