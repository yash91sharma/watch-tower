// Settings: the UI settings form, Web Push device subscriptions, the secret state (env vars set the secrets), export and import.
// Save is on only when the form has changes. The page asks before the admin leaves with unsaved changes.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useId, useState, type SubmitEvent } from "react";

import { api, unwrap } from "@/api/client";
import { settingsQuery } from "@/api/queries";
import type { AlertPresetOut, SecretState, Settings } from "@/api/types";
import { ConfigFile } from "@/components/ConfigFile";
import { Field } from "@/components/Field";
import { FormError } from "@/components/FormError";
import { LeaveGuard } from "@/components/LeaveGuard";
import { McpTokens } from "@/components/McpTokens";
import { Notifications } from "@/components/Notifications";
import { Passkeys } from "@/components/Passkeys";
import { QueryPending } from "@/components/QueryPending";
import { Section } from "@/components/Section";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { usePageTitle } from "@/lib/pageTitle";

// A `select` field shows the values that the API gives for it (metrics_intervals).
const FIELDS: { key: keyof Settings; label: string; numeric?: boolean; select?: "intervals" | "presets" }[] = [
  { key: "check_interval_hours", label: "Check interval (hours)", numeric: true },
  { key: "restart_count", label: "Restart loop: restarts", numeric: true },
  { key: "restart_window_minutes", label: "Restart loop: window (minutes)", numeric: true },
  { key: "llm_url", label: "LLM URL" },
  { key: "llm_model", label: "LLM model" },
  { key: "metrics_interval_seconds", label: "Metrics interval (seconds)", select: "intervals" },
  { key: "alert_preset", label: "System alerts", select: "presets" },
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
    use: "Lets WT use the LLM server for release note summaries and resource alert triage.",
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
          <SettingsForm values={data.values} intervals={data.metrics_intervals} presets={data.alert_presets} />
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
}: {
  values: Settings;
  intervals: number[];
  presets: AlertPresetOut[];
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

  function onSubmit(event: SubmitEvent) {
    event.preventDefault();
    save.mutate();
  }

  return (
    <form className="space-y-4" onSubmit={onSubmit}>
      {FIELDS.map(({ key, label, numeric, select }) => {
        const onChange = (event: { target: { value: string } }) => {
          setDraft({ ...form, [key]: event.target.value });
          save.reset();
          if (key === "llm_url" || key === "llm_model") testLlm.reset();
        };
        const presetOptions = presets.map((item) => ({ value: item.key, label: item.label }));
        const intervalOptions = intervals.map((item) => ({ value: String(item), label: String(item) }));
        const selectedPreset = presets.find((item) => item.key === form.alert_preset);
        return (
          <div key={key} className="space-y-2">
            {select ? (
              <SelectField
                label={label}
                value={form[key]}
                options={select === "presets" ? presetOptions : intervalOptions}
                description={select === "presets" ? selectedPreset?.description : undefined}
                onChange={onChange}
              />
            ) : (
              <Field label={label} inputMode={numeric ? "numeric" : undefined} value={form[key]} onChange={onChange} />
            )}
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
      })}
      <FormError error={save.error} labels={LABELS} />
      <LeaveGuard when={changed} />
      {/* The buttons stay at the bottom of the window, so that Save is always in view. */}
      <div className="sticky bottom-0 -mx-4 flex flex-wrap items-center gap-3 border-t bg-background/95 px-4 py-3 backdrop-blur">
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

function SelectField({
  label,
  value,
  options,
  description,
  onChange,
}: {
  label: string;
  value: string | undefined;
  options: { value: string; label: string }[];
  description?: string;
  onChange: (event: { target: { value: string } }) => void;
}) {
  const id = useId();
  return (
    <div className="space-y-1.5">
      <Label htmlFor={id}>{label}</Label>
      <select id={id} value={value} onChange={onChange} className="h-8 rounded-lg border bg-background px-2 text-sm">
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
      {description && <p className="text-xs text-muted-foreground">{description}</p>}
    </div>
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
