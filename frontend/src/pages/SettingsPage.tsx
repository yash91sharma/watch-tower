// Settings: 7 expandable sections (alerts, health check defaults, checks, LLM, login and access,
// notifications, secrets and backup). All start closed, and the browser keeps the open ones. Each setting
// has an (i) with its help and its default. The API sends the default labels and the summary in each header.
// One Save bar at the end of the page stays at the bottom of the window, so that Save is always in view. It
// saves the form fields of all sections. Save is on only when the form has changes, and a closed section with
// changes says "Unsaved". A save error opens the sections of the wrong fields. The page asks before the admin
// leaves with unsaved changes.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type ReactNode, type SubmitEvent } from "react";

import { api, ApiError, unwrap } from "@/api/client";
import { settingsQuery } from "@/api/queries";
import type { SecretState, Settings, SettingsOut } from "@/api/types";
import { ConfigFile } from "@/components/settings/ConfigFile";
import { McpTokens } from "@/components/settings/McpTokens";
import { Notifications } from "@/components/settings/Notifications";
import { Passkeys } from "@/components/settings/Passkeys";
import { SETTINGS_OPEN_KEY, SETTINGS_SECTIONS, type SettingsSectionId } from "@/components/settings/sections";
import { FIELD_HELP, PART_HELP } from "@/components/settings/settingsHelp";
import { CollapsibleSection } from "@/components/ui/CollapsibleSection";
import { ExpandCollapseAll } from "@/components/ui/ExpandCollapseAll";
import { Field, SelectField } from "@/components/ui/Field";
import { FormError } from "@/components/ui/FormError";
import { HelpButton, type Help } from "@/components/ui/HelpButton";
import { LeaveGuard } from "@/components/ui/LeaveGuard";
import { QueryPending } from "@/components/ui/QueryPending";
import { Section } from "@/components/ui/Section";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { useExpanded } from "@/lib/collapsed";
import { usePageTitle } from "@/lib/pageTitle";

// A `select` field shows the values that the API gives for it (metrics_intervals, alert_presets,
// traffic_presets, uptime_intervals), or On and Off. `section`: the section of the field.
type Select = "intervals" | "presets" | "traffic" | "uptime" | "onoff";
interface FieldSpec {
  key: keyof Settings;
  label: string;
  section: SettingsSectionId;
  numeric?: boolean;
  select?: Select;
}
const FIELDS: FieldSpec[] = [
  { key: "alert_preset", label: "System alerts", section: "alerts", select: "presets" },
  { key: "traffic_alert_preset", label: "Traffic and log alerts", section: "alerts", select: "traffic" },
  { key: "uptime_interval_minutes", label: "Uptime check: interval", section: "health", select: "uptime" },
  { key: "uptime_failures", label: "Uptime check: failures before alert", section: "health", numeric: true },
  { key: "crash_alert", label: "Crash alert", section: "health", select: "onoff" },
  { key: "crash_wait_minutes", label: "Crash alert: wait (minutes)", section: "health", numeric: true },
  { key: "restart_count", label: "Restart loop: restarts", section: "health", numeric: true },
  { key: "restart_window_minutes", label: "Restart loop: window (minutes)", section: "health", numeric: true },
  { key: "check_interval_hours", label: "Check interval (hours)", section: "checks", numeric: true },
  { key: "metrics_interval_seconds", label: "Metrics interval (seconds)", section: "checks", select: "intervals" },
  { key: "llm_url", label: "LLM URL", section: "llm" },
  { key: "llm_model", label: "LLM model", section: "llm" },
];
const ON_OFF = [
  { value: "true", label: "On" },
  { value: "false", label: "Off" },
];
const FORM_ID = "settings-form";

// The label of each field, for the field errors of the API.
const LABELS: Record<string, string> = Object.fromEntries(FIELDS.map(({ key, label }) => [key, label]));

// The secrets in the Secrets and backup section. The LLM API key is in the LLM section.
const SECRETS: { key: Exclude<keyof SecretState, "llm_api_key">; label: string }[] = [
  { key: "github_token", label: "GitHub token" },
  { key: "push_token", label: "Push token" },
  { key: "secret_key", label: "Secret key" },
];

const TITLES: Record<SettingsSectionId, string> = Object.fromEntries(
  SETTINGS_SECTIONS.map((item) => [item.id, item.title]),
) as Record<SettingsSectionId, string>;

type Sections = ReturnType<typeof useExpanded>;

export function SettingsPage() {
  usePageTitle("Settings");
  const { data, error } = useQuery(settingsQuery);
  const sections = useExpanded(SETTINGS_OPEN_KEY);
  return (
    <div className="max-w-xl space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-xl font-semibold">Settings</h1>
        <ExpandCollapseAll
          onExpand={() => {
            sections.expandAll(SETTINGS_SECTIONS.map((item) => item.id));
          }}
          onCollapse={sections.collapseAll}
        />
      </div>
      {data === undefined ? <QueryPending error={error} /> : <SettingsBody data={data} sections={sections} />}
    </div>
  );
}

/** The text of each input. No value is an empty text. */
function formValues(values: Settings): Record<string, string> {
  return Object.fromEntries(FIELDS.map(({ key }) => [key, String(values[key] ?? "")]));
}

function SettingsBody({ data, sections }: { data: SettingsOut; sections: Sections }) {
  const queryClient = useQueryClient();
  // Derive saved values from props so background refetches update the clean form.
  const saved = formValues(data.values);
  const [draft, setDraft] = useState<Record<string, string> | null>(null);
  const form = draft ?? saved;
  const isChanged = (field: FieldSpec) => form[field.key] !== saved[field.key];
  const changed = FIELDS.some(isChanged);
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
    onError: (error) => {
      // Open the sections of the wrong fields, so that the admin sees them.
      const wrong = new Set(error instanceof ApiError ? error.fields.map((item) => item.field) : []);
      sections.open(FIELDS.filter((field) => wrong.has(field.key)).map((field) => field.section));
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
  // The summary of the saved values in the header of each section (the API makes the texts).
  const summary: Partial<Record<SettingsSectionId, string>> = data.summary;
  const canTestLlm = Boolean(form.llm_url?.trim() && form.llm_model?.trim());
  // The text of the selected preset of each preset select.
  const descriptions: Partial<Record<keyof Settings, string | undefined>> = {
    alert_preset: data.alert_presets.find((item) => item.key === form.alert_preset)?.description,
    traffic_alert_preset: data.traffic_presets.find((item) => item.key === form.traffic_alert_preset)?.description,
  };
  const options: Record<Select, { value: string; label: string }[]> = {
    intervals: data.metrics_intervals.map((item) => ({ value: String(item), label: String(item) })),
    presets: data.alert_presets.map((item) => ({ value: item.key, label: item.label })),
    traffic: data.traffic_presets.map((item) => ({ value: item.key, label: item.label })),
    uptime: data.uptime_intervals.map((item) => ({ value: String(item.minutes), label: item.label })),
    onoff: ON_OFF,
  };

  function onSubmit(event: SubmitEvent) {
    event.preventDefault();
    save.mutate();
  }

  function renderField(field: FieldSpec) {
    const { key, label, numeric, select } = field;
    const update = (next: string) => {
      setDraft({ ...form, [key]: next });
      save.reset();
      if (key === "llm_url" || key === "llm_model") testLlm.reset();
    };
    const help = <HelpButton title={label} help={FIELD_HELP[key]} defaultLabel={data.defaults[key]} />;
    return (
      <div key={key} className="space-y-2">
        {select ? (
          <SelectField
            label={label}
            value={form[key]}
            options={options[select]}
            description={descriptions[key]}
            help={help}
            onChange={update}
          />
        ) : (
          <Field
            label={label}
            help={help}
            inputMode={numeric ? "numeric" : undefined}
            value={form[key]}
            onChange={(event) => {
              update(event.target.value);
            }}
          />
        )}
        {key === "traffic_alert_preset" && <p className="text-sm text-muted-foreground">{data.access_log}</p>}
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

  function section(id: SettingsSectionId, children: ReactNode) {
    return (
      <CollapsibleSection
        title={TITLES[id]}
        summary={summary[id]}
        unsaved={FIELDS.some((field) => field.section === id && isChanged(field))}
        open={sections.isOpen(id)}
        onToggle={() => {
          sections.toggle(id);
        }}
      >
        {children}
      </CollapsibleSection>
    );
  }
  const fieldsOf = (id: SettingsSectionId) => FIELDS.filter((field) => field.section === id).map(renderField);

  return (
    <div className="space-y-4">
      {/* The form has the fields of the first 4 sections. The Save button of the bar is outside it (form=). */}
      <form id={FORM_ID} className="space-y-4" onSubmit={onSubmit}>
        {section("alerts", fieldsOf("alerts"))}
        {section("health", fieldsOf("health"))}
        {section("checks", fieldsOf("checks"))}
        {section(
          "llm",
          <>
            {fieldsOf("llm")}
            <SecretRow label="LLM API key" state={data.secrets.llm_api_key} help={PART_HELP.llm_api_key} />
          </>,
        )}
      </form>
      {section(
        "access",
        <>
          <Passkeys />
          <McpTokens />
        </>,
      )}
      {section("notifications", <Notifications />)}
      {section(
        "backup",
        <>
          <Secrets secrets={data.secrets} />
          <ConfigFile />
        </>,
      )}
      <LeaveGuard when={changed} />
      {/* The bar is the last part of the page, so that it stays at the bottom of the window on all of the page.
          On a phone it stays above the bottom tab bar. */}
      <div className="sticky bottom-0 z-10 -mx-4 space-y-2 border-t bg-background/95 px-4 py-3 backdrop-blur max-md:bottom-tabbar">
        <FormError error={save.error} labels={LABELS} />
        <div className="flex flex-wrap items-center gap-3">
          <Button type="submit" form={FORM_ID} disabled={!changed || save.isPending}>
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
      </div>
    </div>
  );
}

/** A secret with its state (env vars set the secrets) and its (i). */
function SecretRow({ label, state, help }: { label: string; state: SecretState[keyof SecretState]; help: Help }) {
  return (
    <div className="flex items-center justify-between gap-2 text-sm">
      <div className="flex items-center gap-1">
        <span className="font-medium">{label}</span>
        <HelpButton title={label} help={help} />
      </div>
      <Badge variant={state === "set" ? "success" : "outline"}>{state}</Badge>
    </div>
  );
}

function Secrets({ secrets }: { secrets: SecretState }) {
  return (
    <Section title="Secrets" level={3}>
      <p className="text-sm text-muted-foreground">Env vars set the secrets. Restart WT after a change.</p>
      <ul className="divide-y rounded-xl border bg-card text-sm shadow-xs">
        {SECRETS.map(({ key, label }) => (
          <li key={key} className="px-3 py-2">
            <SecretRow label={label} state={secrets[key]} help={PART_HELP[key]} />
          </li>
        ))}
      </ul>
    </Section>
  );
}
