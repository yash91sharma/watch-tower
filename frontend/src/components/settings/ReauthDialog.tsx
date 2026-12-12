// Step-up identity confirmation dialog for sensitive security changes (passkeys and MCP tokens).
import { useMutation, useQuery } from "@tanstack/react-query";
import { X } from "lucide-react";
import { Dialog } from "radix-ui";
import { useState, type SubmitEvent } from "react";

import { api, ApiError, unwrap } from "@/api/client";
import { authStateQuery } from "@/api/queries";
import { Field, isTotpCode, TOTP_CODE_ERROR, TotpCodeField } from "@/components/ui/Field";
import { FormError } from "@/components/ui/FormError";
import { Button } from "@/components/ui/button";
import {
  getBrowserPasskey,
  PasskeyCancelledError,
  signalUnknownPasskey,
  usePasskeySupported,
} from "@/lib/passkeys";
import { plural } from "@/lib/utils";

interface ReauthDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onConfirmed: () => void;
}

function reauthError(error: Error | null): Error | string | null {
  if (error instanceof PasskeyCancelledError) return null;
  if (error instanceof ApiError && error.status === 429 && error.retryAfter !== null) {
    const minutes = Math.ceil(error.retryAfter / 60);
    return `Too many failed attempts. Try again in ${plural(minutes, "minute", "minutes")}.`;
  }
  return error;
}

/** Catch `reauthRequired` errors, open ReauthDialog, and retry the pending action after confirmation. */
export function useStepUpAction() {
  const [pending, setPending] = useState<(() => void) | null>(null);

  function handleReauth(error: unknown, retry: () => void): boolean {
    if (error instanceof ApiError && error.reauthRequired) {
      setPending(() => retry);
      return true;
    }
    return false;
  }

  function onOpenChange(open: boolean) {
    if (!open) setPending(null);
  }

  function onConfirmed() {
    const retry = pending;
    setPending(null);
    retry?.();
  }

  return {
    handleReauth,
    dialogProps: { open: pending !== null, onOpenChange, onConfirmed },
  };
}

export function ReauthDialog({ open, onOpenChange, onConfirmed }: ReauthDialogProps) {
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      {open && (
        <ReauthDialogContent
          onClose={() => {
            onOpenChange(false);
          }}
          onConfirmed={onConfirmed}
        />
      )}
    </Dialog.Root>
  );
}

function ReauthDialogContent({ onClose, onConfirmed }: { onClose: () => void; onConfirmed: () => void }) {
  const authState = useQuery(authStateQuery);
  const passkeySupported = usePasskeySupported();
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [badCode, setBadCode] = useState(false);

  const showPasskey = Boolean(authState.data?.has_passkeys && passkeySupported);

  const passwordReauth = useMutation({
    mutationFn: async () =>
      unwrap(await api.POST("/api/auth/reauth/password", { body: { password, totp_code: code } })),
    onSuccess: onConfirmed,
  });

  const passkeyReauth = useMutation({
    mutationFn: async () => {
      const options = unwrap(await api.POST("/api/auth/reauth/passkey/begin"));
      const credential = await getBrowserPasskey(options);
      try {
        return unwrap(await api.POST("/api/auth/reauth/passkey/finish", { body: credential }));
      } catch (error) {
        if (error instanceof ApiError && error.status === 404) {
          await signalUnknownPasskey(options.rpId, credential.id);
        }
        throw error;
      }
    },
    onSuccess: onConfirmed,
  });

  function onSubmit(event: SubmitEvent) {
    event.preventDefault();
    passkeyReauth.reset();
    const bad = !isTotpCode(code);
    setBadCode(bad);
    if (!bad) passwordReauth.mutate();
  }

  const busy = passwordReauth.isPending || passkeyReauth.isPending;
  const activeError = badCode ? TOTP_CODE_ERROR : reauthError(passkeyReauth.error ?? passwordReauth.error);

  return (
    <Dialog.Portal>
      <Dialog.Overlay className="fixed inset-0 z-40 bg-black/40" />
      <Dialog.Content className="fixed top-1/2 left-1/2 z-50 flex max-h-[85svh] w-[min(26rem,calc(100vw-2rem))] -translate-x-1/2 -translate-y-1/2 flex-col overscroll-contain rounded-xl border bg-popover shadow-popup">
        <div className="flex items-start gap-3 border-b p-5 pb-4">
          <div className="flex-1 space-y-1">
            <Dialog.Title className="text-lg font-semibold">Confirm your identity</Dialog.Title>
            <Dialog.Description className="text-sm text-muted-foreground">
              Confirm who you are before changing security settings.
            </Dialog.Description>
          </div>
          <Dialog.Close asChild>
            <Button variant="ghost" size="icon-sm" aria-label="Close" title="Close">
              <X aria-hidden />
            </Button>
          </Dialog.Close>
        </div>
        <div className="space-y-4 overflow-y-auto p-5 pt-4">
          {showPasskey && (
            <div className="space-y-4">
              <Button
                type="button"
                className="w-full"
                disabled={busy}
                onClick={() => {
                  setBadCode(false);
                  passwordReauth.reset();
                  passkeyReauth.mutate();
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
            <div className="flex justify-end gap-2">
              <Button type="button" variant="outline" disabled={busy} onClick={onClose}>
                Cancel
              </Button>
              <Button type="submit" disabled={busy}>
                Confirm
              </Button>
            </div>
          </form>
        </div>
      </Dialog.Content>
    </Dialog.Portal>
  );
}
