// Passkeys section on the Settings page: add a passkey, list saved passkeys, remove a
// passkey and sync accepted credentials with the password manager.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useState } from "react";

import { api, unwrap } from "@/api/client";
import { authStateQuery, passkeysQuery } from "@/api/queries";
import type { PasskeyItem, PasskeyState } from "@/api/types";
import { Field } from "@/components/Field";
import { FormError } from "@/components/FormError";
import { QueryPending } from "@/components/QueryPending";
import { RelativeTime } from "@/components/RelativeTime";
import { Section } from "@/components/Section";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import {
  createBrowserPasskey,
  isAutoPasskeyEnabled,
  PasskeyCancelledError,
  setAutoPasskeyEnabled,
  signalUnknownPasskey,
  syncAcceptedPasskeys,
  usePasskeySupported,
} from "@/lib/passkeys";
import { defaultDeviceLabel } from "@/lib/push";

function visibleError(error: Error | null): Error | null {
  return error instanceof PasskeyCancelledError ? null : error;
}

export function Passkeys() {
  const passkeys = useQuery(passkeysQuery);
  const supported = usePasskeySupported();

  return (
    <Section title="Passkeys" className="space-y-3">
      {passkeys.data === undefined || supported === undefined ? (
        <QueryPending error={passkeys.error} />
      ) : (
        <PasskeysBody state={passkeys.data} supported={supported} />
      )}
    </Section>
  );
}

function PasskeysBody({ state, supported }: { state: PasskeyState; supported: boolean }) {
  const queryClient = useQueryClient();
  const autoPasskeyId = useId();
  const [label, setLabel] = useState(() => defaultDeviceLabel());
  const [autoPasskey, setAutoPasskey] = useState(() => isAutoPasskeyEnabled());

  useEffect(() => {
    const accepted = state.passkeys
      .filter((item) => item.rp_id === state.rp_id)
      .map((item) => item.credential_id);
    void syncAcceptedPasskeys(state.rp_id, state.user_id, accepted);
  }, [state]);

  const refresh = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: passkeysQuery.queryKey }),
      queryClient.invalidateQueries({ queryKey: authStateQuery.queryKey }),
    ]);
  };

  const add = useMutation({
    mutationFn: async () => {
      const options = unwrap(await api.POST("/api/passkeys/begin"));
      const credential = await createBrowserPasskey(options);
      try {
        return unwrap(
          await api.POST("/api/passkeys/finish", {
            body: { label, credential },
          }),
        );
      } catch (error) {
        await signalUnknownPasskey(options.rp.id, credential.id);
        throw error;
      }
    },
    onSuccess: async () => {
      setAutoPasskeyEnabled(true);
      setAutoPasskey(true);
      queryClient.setQueryData(authStateQuery.queryKey, (prev) =>
        prev ? { ...prev, has_passkeys: true } : prev,
      );
      await refresh();
    },
  });

  const remove = useMutation({
    mutationFn: async (item: PasskeyItem) => {
      unwrap(
        await api.DELETE("/api/passkeys/{passkey_id}", {
          params: { path: { passkey_id: item.id } },
        }),
      );
    },
    onSuccess: refresh,
  });

  function clearFeedback() {
    add.reset();
    remove.reset();
  }

  return (
    <div className="space-y-3">
      <p className="text-sm text-muted-foreground">
        Log in with one tap using a passkey on this device or password manager. Password and TOTP stay as a fallback.
      </p>

      {!supported ? (
        <p className="text-sm text-muted-foreground">
          This browser does not support passkeys.
        </p>
      ) : state.rp_id === null ? (
        <p className="text-sm text-muted-foreground">
          Open WT through a domain name (not an IP address) to add a passkey.
        </p>
      ) : (
        <div className="flex flex-wrap items-end gap-2">
          <div className="min-w-48 flex-1">
            <Field
              label="Passkey name"
              value={label}
              onChange={(event) => {
                setLabel(event.target.value);
                clearFeedback();
              }}
            />
          </div>
          <Button
            type="button"
            size="sm"
            disabled={add.isPending || label.trim().length === 0}
            onClick={() => {
              clearFeedback();
              add.mutate();
            }}
          >
            Add passkey
          </Button>
        </div>
      )}

      {state.passkeys.length === 0 ? (
        <p className="text-sm text-muted-foreground">No passkeys saved.</p>
      ) : (
        <>
          {supported && state.rp_id !== null && (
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
              <Label htmlFor={autoPasskeyId} className="font-normal">
                Use a passkey automatically on this device
              </Label>
            </div>
          )}
          <ul className="divide-y rounded-xl border bg-card text-sm shadow-xs">
            {state.passkeys.map((item) => (
              <li key={item.id} className="flex items-center justify-between gap-3 px-3 py-2">
                <div className="space-y-0.5">
                  <div className="flex items-center gap-2">
                    <span className="font-medium">{item.label}</span>
                    {item.backed_up && <Badge variant="success">Synced</Badge>}
                  </div>
                  <p className="text-xs text-muted-foreground">
                    Added <RelativeTime iso={item.created} />
                    {" · "}
                    {item.last_used ? (
                      <>
                        Last used <RelativeTime iso={item.last_used} />
                      </>
                    ) : (
                      "Never used"
                    )}
                  </p>
                </div>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  aria-label={`Remove ${item.label}`}
                  disabled={remove.isPending}
                  onClick={() => {
                    clearFeedback();
                    remove.mutate(item);
                  }}
                >
                  Remove
                </Button>
              </li>
            ))}
          </ul>
        </>
      )}

      <FormError error={visibleError(add.error) ?? remove.error} />
    </div>
  );
}
