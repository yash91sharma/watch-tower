// Passkeys section on the Settings page: add a passkey, list saved passkeys, remove a
// passkey and sync accepted credentials with the password manager. When this device already
// has a saved passkey, the add form is disabled and shows "Already enrolled".
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { api, unwrap } from "@/api/client";
import { authStateQuery, passkeysQuery } from "@/api/queries";
import type { PasskeyItem, PasskeyState } from "@/api/types";
import { ReauthDialog, useStepUpAction } from "@/components/settings/ReauthDialog";
import { PART_HELP } from "@/components/settings/settingsHelp";
import { InlineAddForm, ItemList, SettingsItemRow } from "@/components/settings/SettingsList";
import { Badge } from "@/components/ui/badge";
import { CheckboxField } from "@/components/ui/Field";
import { FormError } from "@/components/ui/FormError";
import { HelpButton } from "@/components/ui/HelpButton";
import { MutedText } from "@/components/ui/MutedText";
import { QueryPending } from "@/components/ui/QueryPending";
import { Section } from "@/components/ui/Section";
import { devicePasskeyId, rememberDevicePasskey, useAutoPasskey } from "@/lib/passkeyDevice";
import { createBrowserPasskey, PasskeyCancelledError, usePasskeySupported } from "@/lib/passkeys";
import { signalUnknownPasskey, syncAcceptedPasskeys } from "@/lib/passkeySignal";
import { defaultDeviceLabel } from "@/lib/push";

function visibleError(error: Error | null): Error | null {
  return error instanceof PasskeyCancelledError ? null : error;
}

export function Passkeys() {
  const passkeys = useQuery(passkeysQuery);
  const supported = usePasskeySupported();

  return (
    <Section title="Passkeys" level={3} help={<HelpButton title="Passkeys" help={PART_HELP.passkeys} />} className="space-y-3">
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

  // This device has a saved passkey for this domain: a second passkey here is not necessary.
  const deviceId = devicePasskeyId();
  const enrolled = state.passkeys.some((item) => item.rp_id === state.rp_id && item.credential_id === deviceId);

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
        const item = unwrap(await api.POST("/api/passkeys/finish", { body: { label, credential } }));
        rememberDevicePasskey(credential);
        return item;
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
    onError: (error, variables) => {
      stepUp.onError(error, variables, add);
    },
  });

  const remove = useMutation({
    mutationFn: async (item: PasskeyItem) => {
      unwrap(await api.DELETE("/api/passkeys/{passkey_id}", { params: { path: { passkey_id: item.id } } }));
    },
    onSuccess: refresh,
    onError: (error, item) => {
      stepUp.onError(error, item, remove);
    },
  });

  function clearFeedback() {
    add.reset();
    remove.reset();
  }

  return (
    <div className="space-y-3">
      <MutedText>
        Log in with one tap using a passkey on this device or password manager. Password and TOTP stay as a fallback.
      </MutedText>

      {!supported ? (
        <MutedText>This browser does not support passkeys.</MutedText>
      ) : state.rp_id === null ? (
        <MutedText>Open WT through a domain name (not an IP address) to add a passkey.</MutedText>
      ) : (
        <InlineAddForm
          label="Passkey name"
          value={label}
          actionLabel={enrolled ? "Already enrolled" : "Add passkey"}
          pending={add.isPending}
          disabled={enrolled}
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
        <MutedText>No passkeys saved.</MutedText>
      ) : (
        <>
          {supported && state.rp_id !== null && (
            <CheckboxField
              label="Use a passkey automatically on this device"
              checked={autoPasskey}
              onChange={setAutoPasskey}
            />
          )}
          <ItemList>
            {state.passkeys.map((item) => (
              <SettingsItemRow
                key={item.id}
                label={item.label}
                created={item.created}
                lastUsed={item.last_used}
                meta={item.backed_up && <Badge variant="success">Synced</Badge>}
                removing={remove.isPending}
                removeEffect="You cannot log in with this passkey after that. The password and the TOTP code still work."
                onRemove={() => {
                  clearFeedback();
                  remove.mutate(item);
                }}
              />
            ))}
          </ItemList>
        </>
      )}

      <FormError error={visibleError(add.error) ?? remove.error} />
      <ReauthDialog {...stepUp.dialogProps} />
    </div>
  );
}
