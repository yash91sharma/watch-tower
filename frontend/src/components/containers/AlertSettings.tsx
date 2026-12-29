// The traffic and log alerts of an app: each of the 4 alerts on or off, and the numbers that replace
// the Settings preset. An empty number uses the preset: the API gives its value as the placeholder.
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type SubmitEvent, useEffect } from "react";

import { api, unwrap } from "@/api/client";
import { showSavedContainer } from "@/api/queries";
import type { AlertConfig, AlertConfigIn } from "@/api/types";
import { ALERT_HELP } from "@/components/containers/settingsHelp";
import { Field, SelectField } from "@/components/ui/Field";
import { FormError } from "@/components/ui/FormError";
import { HelpButton } from "@/components/ui/HelpButton";
import { MutedText } from "@/components/ui/MutedText";
import { SaveActions } from "@/components/ui/SaveActions";
import { Section } from "@/components/ui/Section";
import { type FormValues, keysOf, toBody, toFormValues, useDraftForm } from "@/lib/draftForm";

type Key = keyof AlertConfigIn;
type Toggle = "alert_errors" | "alert_slow" | "alert_log_errors" | "alert_auth";
type NumberKey = Exclude<Key, Toggle>;

// The label of each input, also for the field errors of the API.
const LABELS: Record<Key, string> = {
  alert_errors: "Server errors alert",
  alert_error_percent: "Server errors: limit (%)",
  alert_min_requests: "Server errors: minimum requests",
  alert_slow: "Slow responses alert",
  alert_p95_ms: "Slow responses: p95 limit (ms)",
  alert_log_errors: "Error lines alert",
  alert_error_lines: "Error lines: limit in 10 min",
  alert_auth: "Failed logins alert",
  alert_failed_logins: "Failed logins: limit in 10 min",
};

// Each alert with its numbers and the key of their placeholder (the preset value).
const ALERTS: { toggle: Toggle; numbers: { key: NumberKey; default: keyof AlertConfig["defaults"] }[] }[] = [
  {
    toggle: "alert_errors",
    numbers: [
      { key: "alert_error_percent", default: "error_percent" },
      { key: "alert_min_requests", default: "min_requests" },
    ],
  },
  { toggle: "alert_slow", numbers: [{ key: "alert_p95_ms", default: "p95_ms" }] },
  { toggle: "alert_log_errors", numbers: [{ key: "alert_error_lines", default: "error_lines" }] },
  { toggle: "alert_auth", numbers: [{ key: "alert_failed_logins", default: "failed_logins" }] },
];

// An empty text is on: the API saves no value.
const ON_OFF = [
  { value: "", label: "On" },
  { value: "false", label: "Off" },
];

/** The text of each input. An alert is on unless it is false. */
function formValues(config: AlertConfig): FormValues<Key> {
  const values = toFormValues(keysOf(LABELS), config);
  for (const { toggle } of ALERTS) values[toggle] = config[toggle] === false ? "false" : "";
  return values;
}

interface AlertSettingsProps {
  name: string;
  config: AlertConfig;
  /** Tells the page if the form has unsaved changes. */
  onChangedChange: (changed: boolean) => void;
}

export function AlertSettings({ name, config, onChangedChange }: AlertSettingsProps) {
  const queryClient = useQueryClient();
  const form = useDraftForm(formValues(config));
  useEffect(() => {
    onChangedChange(form.changed);
  }, [form.changed, onChangedChange]);
  const save = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.PUT("/api/containers/{name}/alert-config", {
          params: { path: { name } },
          body: toBody<AlertConfigIn>(form.values),
        }),
      ),
    onSuccess: (saved) => {
      showSavedContainer(queryClient, name, { alert_config: saved });
      form.discard();
    },
  });

  function update(key: Key, value: string) {
    form.update(key, value);
    save.reset();
  }

  function onSubmit(event: SubmitEvent) {
    event.preventDefault();
    save.mutate();
  }

  return (
    <Section title="Alerts for this app">
      {config.note && <MutedText>{config.note}</MutedText>}
      <form className="space-y-4" onSubmit={onSubmit}>
        {ALERTS.map(({ toggle, numbers }) => (
          <div key={toggle} className="space-y-3">
            <SelectField
              label={LABELS[toggle]}
              help={<HelpButton title={LABELS[toggle]} help={ALERT_HELP[toggle]} />}
              value={form.values[toggle]}
              options={ON_OFF}
              onChange={(value) => {
                update(toggle, value);
              }}
            />
            {numbers.map((item) => (
              <Field
                key={item.key}
                label={LABELS[item.key]}
                help={
                  <HelpButton
                    title={LABELS[item.key]}
                    help={ALERT_HELP[item.key]}
                    defaultText={config.defaults[item.default]}
                  />
                }
                inputMode="decimal"
                placeholder={config.defaults[item.default]}
                value={form.values[item.key]}
                onChange={(value) => {
                  update(item.key, value);
                }}
              />
            ))}
          </div>
        ))}
        <FormError error={save.error} labels={LABELS} />
        <SaveActions
          size="sm"
          changed={form.changed}
          saving={save.isPending}
          saved={save.isSuccess}
          onDiscard={() => {
            form.discard();
            save.reset();
          }}
        />
      </form>
    </Section>
  );
}
