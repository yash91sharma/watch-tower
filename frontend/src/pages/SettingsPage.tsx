// Settings: the UI settings form (with the health check defaults), Web Push device subscriptions, the secret
// state (env vars set the secrets), export and import.
// Save is on only when the form has changes. The page asks before the admin leaves with unsaved changes.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type SubmitEvent } from "react";

import { api, unwrap } from "@/api/client";
import { settingsQuery } from "@/api/queries";
import type { AlertPresetOut, SecretState, Settings, UptimeIntervalOut } from "@/api/types";
import { ConfigFile } from "@/components/settings/ConfigFile";
import { Field, SelectField } from "@/components/ui/Field";
import { FormError } from "@/components/ui/FormError";
import { LeaveGuard } from "@/components/ui/LeaveGuard";
import { McpTokens } from "@/components/settings/McpTokens";
import { Notifications } from "@/components/settings/Notifications";
import { Passkeys } from "@/components/settings/Passkeys";
import { QueryPending } from "@/components/ui/QueryPending";
import { Section } from "@/components/ui/Section";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { usePageTitle } from "@/lib/pageTitle";

// A `select` field shows the values that the API gives for it (metrics_intervals, alert_presets,
// traffic_presets, uptime_intervals), or On and Off. `health`: the field is in the Health checks section.
type Select = "intervals" | "presets" | "traffic" | "uptime" | "onoff";
const FIELDS: { key: keyof Settings; label: string; numeric?: boolean; select?: Select; health?: boolean }[] = [
  { key: "check_interval_hours", label: "Check interval (hours)", numeric: true },
  { key: "llm_url", label: "LLM URL" },
  { key: "llm_model", label: "LLM model" },
  { key: "metrics_interval_seconds", label: "Metrics interval (seconds)", select: "intervals" },
  { key: "alert_preset", label: "System alerts", select: "presets" },
  { key: "traffic_alert_preset", label: "Traffic and log alerts", select: "traffic" },
  { key: "uptime_interval_minutes", label: "Uptime check: interval", select: "uptime", health: true },
  { key: "uptime_failures", label: "Uptime check: failures before alert", numeric: true, health: true },
  { key: "crash_alert", label: "Crash alert", select: "onoff", health: true },
  { key: "crash_wait_minutes", label: "Crash alert: wait (minutes)", numeric: true, health: true },
  { key: "restart_count", label: "Restart loop: restarts", numeric: true, health: true },
  { key: "restart_window_minutes", label: "Restart loop: window (minutes)", numeric: true, health: true },
];
const ON_OFF = [
  { value: "true", label: "On" },
  { value: "false", label: "Off" },
];

// The label of each field, for the field errors of the API.
const LABELS: Record<string, string> = Object.fromEntries(FIELDS.map(({ key, label }) => [key, label]));

// `use`: what WT uses the secret for (static help text).
const SECRETS: { key: keyof SecretState; label: string; use: string }[] = [
  { key: "github_token", label: "GitHub token", use: "Gives a higher GitHub API rate limit for the update checks." },
  { key: "push_token", label: "Push token", use: "Lets scripts send Web Push notifications through POST /api/push/send." },
  {
    key: "llm_api_key",
    label: "LLM API key",
    use: "Lets WT use the LLM server for release note summaries and the text of the alert and health pushes.",
  },
  { key: "secret_key", label: "Secret key", use: "Encrypts the TOTP secret and Web Push keys in wt.db." },
];

export function SettingsPage() {
  usePageTitle("Settings");
  const { data, error } = useQuery(settingsQuery);
  return (
    <div className="max-w-xl space-y-6">
      <h1 className="text-xl font-semibold">Settings</h1>
      {data === undefined ? (
        <QueryPending error={error} />
      ) : (
        <>
          <SettingsForm
            values={data.values}
            intervals={data.metrics_intervals}
            presets={data.alert_presets}
            trafficPresets={data.traffic_presets}
            accessLog={data.access_log}
            uptimeIntervals={data.uptime_intervals}
          />
          <Passkeys />
          <Notifications />
          <McpTokens />
          <Secrets secrets={data.secrets} />
        </>
      )}
      <ConfigFile />
    </div>
  );
}

/** The text of each input. No value is an empty text. */
function formValues(values: Settings): Record<string, string> {
  return Object.fromEntries(FIELDS.map(({ key }) => [key, String(values[key] ?? "")]));
}

function SettingsForm({
  values,
  intervals,
  presets,
  trafficPresets,
  accessLog,
  uptimeIntervals,
}: {
  values: Settings;
  intervals: number[];
  presets: AlertPresetOut[];
  trafficPresets: AlertPresetOut[];
  /** The status of the Traefik access log (under the traffic preset). */
  accessLog: string;
  uptimeIntervals: UptimeIntervalOut[];
}) {
  const queryClient = useQueryClient();
  // Derive saved values from props so background refetches update the clean form.
  const saved = formValues(values);
  const [draft, setDraft] = useState<Record<string, string> | null>(null);
  const form = draft ?? saved;
  const changed = FIELDS.some(({ key }) => form[key] !== saved[key]);
  // The form sends the text of each input. The backend validates and converts the
  // values (for example "24" to 24, "" to null) and gives an error per field.
  const body = form as unknown as Settings;
  const save = useMutation({
    mutationFn: async () => unwrap(await api.PUT("/api/settings", { body })),
    onSuccess: (result) => {
      queryClient.setQueryData(settingsQuery.queryKey, result);
      // The form shows the values as the backend saved them (for example "024" as "24").
      setDraft(null);
    },
  });

  const testLlm = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.POST("/api/settings/llm/test", {
          body: { llm_url: form.llm_url, llm_model: form.llm_model },
        }),
      ),
  });
  const canTestLlm = Boolean(form.llm_url?.trim() && form.llm_model?.trim());
  const presetOptions = presets.map((item) => ({ value: item.key, label: item.label }));
  const intervalOptions = intervals.map((item) => ({ value: String(item), label: String(item) }));
  // The text of the selected preset of each preset select.
  const descriptions: Partial<Record<keyof Settings, string | undefined>> = {
    alert_preset: presets.find((item) => item.key === form.alert_preset)?.description,
    traffic_alert_preset: trafficPresets.find((item) => item.key === form.traffic_alert_preset)?.description,
  };
  const options: Record<Select, { value: string; label: string }[]> = {
    intervals: intervalOptions,
    presets: presetOptions,
    traffic: trafficPresets.map((item) => ({ value: item.key, label: item.label })),
    uptime: uptimeIntervals.map((item) => ({ value: String(item.minutes), label: item.label })),
    onoff: ON_OFF,
  };

  function onSubmit(event: SubmitEvent) {
    event.preventDefault();
    save.mutate();
  }

  function renderField({ key, label, numeric, select }: (typeof FIELDS)[number]) {
    const update = (next: string) => {
      setDraft({ ...form, [key]: next });
      save.reset();
      if (key === "llm_url" || key === "llm_model") testLlm.reset();
    };
    return (
      <div key={key} className="space-y-2">
        {select ? (
          <SelectField
            label={label}
            value={form[key]}
            options={options[select]}
            description={descriptions[key]}
            onChange={update}
          />
        ) : (
          <Field
            label={label}
            inputMode={numeric ? "numeric" : undefined}
            value={form[key]}
            onChange={(event) => {
              update(event.target.value);
            }}
          />
        )}
        {key === "traffic_alert_preset" && <p className="text-sm text-muted-foreground">{accessLog}</p>}
        {key === "llm_model" && (
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-3">
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={!canTestLlm || testLlm.isPending}
                onClick={() => {
                  testLlm.mutate();
                }}
              >
                Test connection
              </Button>
              {testLlm.isSuccess && (
                <span role="status" className="text-sm text-muted-foreground">
                  LLM connection works ({testLlm.data.latency_ms} ms).
                </span>
              )}
            </div>
            <FormError error={testLlm.error} labels={LABELS} />
          </div>
        )}
      </div>
    );
  }

  return (
    <form className="space-y-4" onSubmit={onSubmit}>
      {FIELDS.filter((field) => !field.health).map(renderField)}
      <Section title="Health checks" className="space-y-4 pt-2">
        {FIELDS.filter((field) => field.health).map(renderField)}
      </Section>
      <FormError error={save.error} labels={LABELS} />
      <LeaveGuard when={changed} />
      {/* The buttons stay at the bottom of the window, so that Save is always in view. On a phone they
          stay above the bottom tab bar. */}
      <div className="sticky bottom-0 z-10 -mx-4 flex max-md:bottom-tabbar flex-wrap items-center gap-3 border-t bg-background/95 px-4 py-3 backdrop-blur">
        <Button type="submit" disabled={!changed || save.isPending}>
          Save
        </Button>
        {changed && (
          <Button
            type="button"
            variant="ghost"
            onClick={() => {
              setDraft(null);
              save.reset();
              testLlm.reset();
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
  );
}

function Secrets({ secrets }: { secrets: SecretState }) {
  return (
    <Section title="Secrets">
      <p className="text-sm text-muted-foreground">Env vars set the secrets. Restart WT after a change.</p>
      <ul className="divide-y rounded-xl border bg-card text-sm shadow-xs">
        {SECRETS.map(({ key, label, use }) => (
          <li key={key} className="space-y-0.5 px-3 py-2">
            <div className="flex items-center justify-between gap-2">
              <span className="font-medium">{label}</span>
              <Badge variant={secrets[key] === "set" ? "success" : "outline"}>{secrets[key]}</Badge>
            </div>
            <p className="text-muted-foreground">{use}</p>
          </li>
        ))}
      </ul>
    </Section>
  );
}
