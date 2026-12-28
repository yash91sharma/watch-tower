// Web Push notifications section on the Settings page: subscribe this browser or PWA,
// view and remove subscribed devices, and send a test notification.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, unwrap } from "@/api/client";
import { pushQuery } from "@/api/queries";
import type { PushState, PushDevice } from "@/api/types";
import { PART_HELP } from "@/components/settings/settingsHelp";
import { InlineAddForm, ItemList, SettingsItemRow } from "@/components/settings/SettingsList";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { FormError } from "@/components/ui/FormError";
import { HelpButton } from "@/components/ui/HelpButton";
import { MutedText } from "@/components/ui/MutedText";
import { QueryPending } from "@/components/ui/QueryPending";
import { Section } from "@/components/ui/Section";
import {
  defaultDeviceLabel,
  readBrowserPushState,
  subscribeBrowser,
  unsubscribeBrowser,
  type BrowserPushState,
} from "@/lib/push";

const browserPushQueryKey = ["push", "browser"] as const;

export function Notifications() {
  const push = useQuery(pushQuery);
  const browser = useQuery({ queryKey: browserPushQueryKey, queryFn: readBrowserPushState });

  return (
    <Section title="Devices" level={3} help={<HelpButton title="Devices" help={PART_HELP.devices} />} className="space-y-3">
      {push.data === undefined || browser.data === undefined ? (
        <QueryPending error={push.error ?? browser.error} />
      ) : (
        <NotificationsBody state={push.data} browser={browser.data} />
      )}
    </Section>
  );
}

function NotificationsBody({ state, browser }: { state: PushState; browser: BrowserPushState }) {
  const queryClient = useQueryClient();
  const [label, setLabel] = useState(() => defaultDeviceLabel());
  const currentEndpointHash = browser.supported ? browser.endpointHash : null;
  const isCurrentSubscribed =
    currentEndpointHash !== null && state.subscriptions.some((item) => item.endpoint_hash === currentEndpointHash);

  const refresh = async () => {
    // Prefix-matches both ["push"] and ["push", "browser"].
    await queryClient.invalidateQueries({ queryKey: pushQuery.queryKey });
  };

  const enable = useMutation({
    mutationFn: async () => {
      const subscription = await subscribeBrowser(state.vapid_public_key);
      return unwrap(await api.POST("/api/push/subscriptions", { body: { ...subscription, label } }));
    },
    onSuccess: refresh,
  });

  const remove = useMutation({
    mutationFn: async (item: PushDevice) => {
      unwrap(await api.DELETE("/api/push/subscriptions/{subscription_id}", { params: { path: { subscription_id: item.id } } }));
      if (currentEndpointHash !== null && item.endpoint_hash === currentEndpointHash) await unsubscribeBrowser();
    },
    onSuccess: refresh,
  });

  const sendTest = useMutation({
    mutationFn: async () => {
      unwrap(await api.POST("/api/push/test"));
    },
    onSettled: refresh,
  });

  function clearFeedback() {
    enable.reset();
    remove.reset();
    sendTest.reset();
  }

  return (
    <div className="space-y-3">
      <MutedText>End-to-end encrypted Web Push notifications for this browser or installed PWA.</MutedText>

      {!browser.supported ? (
        <MutedText>This browser does not support Web Push. On iOS, add WT to the Home Screen first.</MutedText>
      ) : browser.permission === "denied" ? (
        <MutedText>
          Notifications are blocked in browser settings. Allow notifications for this site to enable push.
        </MutedText>
      ) : !isCurrentSubscribed ? (
        <InlineAddForm
          label="Device name"
          value={label}
          actionLabel="Enable on this device"
          pending={enable.isPending}
          onChange={(next) => {
            setLabel(next);
            clearFeedback();
          }}
          onSubmit={() => {
            clearFeedback();
            enable.mutate();
          }}
        />
      ) : null}

      {state.subscriptions.length === 0 ? (
        <MutedText>No devices subscribed.</MutedText>
      ) : (
        <ItemList>
          {state.subscriptions.map((item) => (
            <SettingsItemRow
              key={item.id}
              label={item.label}
              created={item.created}
              meta={
                <>
                  {currentEndpointHash === item.endpoint_hash && <Badge variant="success">This device</Badge>}
                  {item.delivery_status && <Badge variant="warning">{item.delivery_status}</Badge>}
                </>
              }
              removing={remove.isPending}
              removeEffect="The device gets no more notifications, until you enable them on it again."
              onRemove={() => {
                clearFeedback();
                remove.mutate(item);
              }}
            />
          ))}
        </ItemList>
      )}

      {state.subscriptions.length > 0 && (
        <div className="flex flex-wrap items-center gap-3">
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={sendTest.isPending}
            onClick={() => {
              clearFeedback();
              sendTest.mutate();
            }}
          >
            Send test notification
          </Button>
          {sendTest.isSuccess && (
            <MutedText role="status">Test notification sent.</MutedText>
          )}
        </div>
      )}

      <FormError error={enable.error ?? remove.error ?? sendTest.error} />
    </div>
  );
}
