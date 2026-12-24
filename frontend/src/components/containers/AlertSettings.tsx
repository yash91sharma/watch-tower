// The traffic and log alert settings of an app ("Alerts for this app"): each of the 4 alerts
// on or off, and the numbers that replace the Settings preset. An empty number uses the
// preset: the API gives its value as the placeholder, and converts the text of each input.
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type SubmitEvent } from "react";

import { api, unwrap } from "@/api/client";
import { containersQuery } from "@/api/queries";
import type { AlertConfig, AlertConfigIn } from "@/api/types";
import { Field, SelectField } from "@/components/ui/Field";
import { FormError } from "@/components/ui/FormError";
import { Section } from "@/components/ui/Section";
import { Button } from "@/components/ui/button";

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
const KEYS = Object.keys(LABELS) as Key[];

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

/** The text of each input. An alert is on unless it is false. No number is an empty text. */
function formValues(config: AlertConfig): Record<Key, string> {
  return Object.fromEntries(
    KEYS.map((key) => {
      const value = config[key];
      if (typeof value === "boolean") return [key, value ? "" : "false"];
      return [key, String(value ?? "")];
    }),
  ) as Record<Key, string>;
}

export function AlertSettings({ name, config }: { name: string; config: AlertConfig }) {
  const queryClient = useQueryClient();
  const saved = formValues(config);
  const [draft, setDraft] = useState<Record<Key, string> | null>(null);
  const form = draft ?? saved;
  const changed = KEYS.some((key) => form[key] !== saved[key]);

  const save = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.PUT("/api/containers/{name}/alert-config", {
          params: { path: { name } },
          body: form as unknown as AlertConfigIn,
        }),
      ),
    onSuccess: async () => {
      setDraft(null);
      await queryClient.invalidateQueries({ queryKey: containersQuery.queryKey });
    },
  });

  function update(key: Key, value: string) {
    setDraft({ ...form, [key]: value });
    save.reset();
  }

  function onSubmit(event: SubmitEvent) {
    event.preventDefault();
    save.mutate();
  }

  return (
    <Section title="Alerts for this app">
      {config.note && <p className="text-sm text-muted-foreground">{config.note}</p>}
      <form className="space-y-4" onSubmit={onSubmit}>
        {ALERTS.map((alert) => (
          <div key={alert.toggle} className="space-y-3">
            <SelectField
              label={LABELS[alert.toggle]}
              value={form[alert.toggle]}
              options={ON_OFF}
              onChange={(value) => {
                update(alert.toggle, value);
              }}
            />
            {alert.numbers.map((item) => (
              <Field
                key={item.key}
                label={LABELS[item.key]}
                inputMode="decimal"
                placeholder={config.defaults[item.default]}
                value={form[item.key]}
                onChange={(event) => {
                  update(item.key, event.target.value);
                }}
              />
            ))}
          </div>
        ))}
        <FormError error={save.error} labels={LABELS} />
        <div className="flex flex-wrap items-center gap-3">
          <Button type="submit" size="sm" disabled={!changed || save.isPending}>
            Save
          </Button>
          {changed && (
            <Button
              type="button"
              size="sm"
              variant="ghost"
              onClick={() => {
                setDraft(null);
                save.reset();
              }}
            >
              Discard
            </Button>
          )}
          {changed && <span className="text-sm font-medium text-warning">Unsaved changes</span>}
          {save.isSuccess && (
            <span role="status" className="text-sm text-muted-foreground">
              Saved.
            </span>
          )}
        </div>
      </form>
    </Section>
  );
}
