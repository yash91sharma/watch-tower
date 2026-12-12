// Passkeys section on the Settings page: add a passkey, list saved passkeys, remove a
// passkey and sync accepted credentials with the password manager.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { api, unwrap } from "@/api/client";
import { authStateQuery, passkeysQuery } from "@/api/queries";
import type { PasskeyItem, PasskeyState } from "@/api/types";
import { ReauthDialog, useStepUpAction } from "@/components/settings/ReauthDialog";
import { InlineAddForm, SettingsItemRow } from "@/components/settings/SettingsList";
import { CheckboxField } from "@/components/ui/Field";
import { FormError } from "@/components/ui/FormError";
import { QueryPending } from "@/components/ui/QueryPending";
import { Section } from "@/components/ui/Section";
import { Badge } from "@/components/ui/badge";
import {
  createBrowserPasskey,
  PasskeyCancelledError,
  signalUnknownPasskey,
  syncAcceptedPasskeys,
  useAutoPasskey,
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
  const [label, setLabel] = useState(() => defaultDeviceLabel());
  const [autoPasskey, setAutoPasskey] = useAutoPasskey();
  const stepUp = useStepUpAction();

  useEffect(() => {
    const accepted = state.passkeys.filter((item) => item.rp_id === state.rp_id).map((item) => item.credential_id);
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
        return unwrap(await api.POST("/api/passkeys/finish", { body: { label, credential } }));
      } catch (error) {
        await signalUnknownPasskey(options.rp.id, credential.id);
        throw error;
      }
    },
    onSuccess: async () => {
      setAutoPasskey(true);
      queryClient.setQueryData(authStateQuery.queryKey, (prev) => (prev ? { ...prev, has_passkeys: true } : prev));
      await refresh();
    },
    onError: (error) => {
      if (
        stepUp.handleReauth(error, () => {
          add.mutate();
        })
      ) {
        add.reset();
      }
    },
  });

  const remove = useMutation({
    mutationFn: async (item: PasskeyItem) => {
      unwrap(await api.DELETE("/api/passkeys/{passkey_id}", { params: { path: { passkey_id: item.id } } }));
    },
    onSuccess: refresh,
    onError: (error, item) => {
      if (
        stepUp.handleReauth(error, () => {
          remove.mutate(item);
        })
      ) {
        remove.reset();
      }
    },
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
        <p className="text-sm text-muted-foreground">This browser does not support passkeys.</p>
      ) : state.rp_id === null ? (
        <p className="text-sm text-muted-foreground">
          Open WT through a domain name (not an IP address) to add a passkey.
        </p>
      ) : (
        <InlineAddForm
          label="Passkey name"
          value={label}
          actionLabel="Add passkey"
          pending={add.isPending}
          onChange={(next) => {
            setLabel(next);
            clearFeedback();
          }}
          onSubmit={() => {
            clearFeedback();
            add.mutate();
          }}
        />
      )}

      {state.passkeys.length === 0 ? (
        <p className="text-sm text-muted-foreground">No passkeys saved.</p>
      ) : (
        <>
          {supported && state.rp_id !== null && (
            <CheckboxField
              label="Use a passkey automatically on this device"
              checked={autoPasskey}
              onChange={setAutoPasskey}
            />
          )}
          <ul className="divide-y rounded-xl border bg-card text-sm shadow-xs">
            {state.passkeys.map((item) => (
              <SettingsItemRow
                key={item.id}
                label={item.label}
                created={item.created}
                lastUsed={item.last_used}
                meta={item.backed_up && <Badge variant="success">Synced</Badge>}
                removing={remove.isPending}
                onRemove={() => {
                  clearFeedback();
                  remove.mutate(item);
                }}
              />
            ))}
          </ul>
        </>
      )}

      <FormError error={visibleError(add.error) ?? remove.error} />
      <ReauthDialog {...stepUp.dialogProps} />
    </div>
  );
}
