// The sections of the Settings page. One Save bar at the end of the page stays at the bottom of the
// window. It saves the fields of all sections. A closed section with changes says "Unsaved", and a
// save error opens the sections of the wrong fields.
import { useMutation, useQueryClient } from "@tanstack/react-query";
import type { ReactNode, SubmitEvent } from "react";

import { api, ApiError, unwrap } from "@/api/client";
import { settingsQuery } from "@/api/queries";
import type { Settings, SettingsOut } from "@/api/types";
import { ConfigFile } from "@/components/settings/ConfigFile";
import { FIELDS, type FieldSpec, LABELS, type SelectKind, type SettingKey } from "@/components/settings/fields";
import { LlmTest, useLlmTest } from "@/components/settings/LlmTest";
import { McpTokens } from "@/components/settings/McpTokens";
import { Notifications } from "@/components/settings/Notifications";
import { Passkeys } from "@/components/settings/Passkeys";
import { SecretRow, Secrets } from "@/components/settings/Secrets";
import { SETTINGS_SECTIONS, type SettingsSectionId } from "@/components/settings/sections";
import { FIELD_HELP } from "@/components/settings/settingsHelp";
import { CollapsibleSection } from "@/components/ui/CollapsibleSection";
import { Field, SelectField } from "@/components/ui/Field";
import { FormError } from "@/components/ui/FormError";
import { HelpButton } from "@/components/ui/HelpButton";
import { LeaveGuard } from "@/components/ui/LeaveGuard";
import { MutedText } from "@/components/ui/MutedText";
import { SaveActions } from "@/components/ui/SaveActions";
import type { SelectOption } from "@/components/ui/select";
import type { useExpanded } from "@/lib/collapsed";
import { toBody, toFormValues, useDraftForm } from "@/lib/draftForm";

const FORM_ID = "settings-form";
const FIELD_KEYS = FIELDS.map(({ key }) => key);

const ON_OFF = [
  { value: "true", label: "On" },
  { value: "false", label: "Off" },
];

function selectOptions(data: SettingsOut): Record<SelectKind, SelectOption[]> {
  return {
    intervals: data.metrics_intervals.map((item) => ({ value: String(item), label: String(item) })),
    presets: data.alert_presets.map((item) => ({ value: item.key, label: item.label })),
    traffic: data.traffic_presets.map((item) => ({ value: item.key, label: item.label })),
    uptime: data.uptime_intervals.map((item) => ({ value: String(item.minutes), label: item.label })),
    onoff: ON_OFF,
  };
}

interface SettingsBodyProps {
  data: SettingsOut;
  sections: ReturnType<typeof useExpanded>;
}

export function SettingsBody({ data, sections }: SettingsBodyProps) {
  const queryClient = useQueryClient();
  const form = useDraftForm(toFormValues(FIELD_KEYS, data.values));
  const { values } = form;
  const llmTest = useLlmTest(values.llm_url, values.llm_model);
  const save = useMutation({
    mutationFn: async () => unwrap(await api.PUT("/api/settings", { body: toBody<Settings>(values) })),
    onSuccess: (result) => {
      queryClient.setQueryData(settingsQuery.queryKey, result);
      // The form shows the values as the backend saved them (for example "024" as "24").
      form.discard();
    },
    onError: (error) => {
      const wrong = new Set(error instanceof ApiError ? error.fields.map((item) => item.field) : []);
      sections.open(FIELDS.filter((field) => wrong.has(field.key)).map((field) => field.section));
    },
  });

  const options = selectOptions(data);
  // The text of the selected preset, and what else shows under a field.
  const descriptions: Partial<Record<SettingKey, string>> = {
    alert_preset: data.alert_presets.find((item) => item.key === values.alert_preset)?.description,
    traffic_alert_preset: data.traffic_presets.find((item) => item.key === values.traffic_alert_preset)?.description,
  };
  const extras: Partial<Record<SettingKey, ReactNode>> = {
    traffic_alert_preset: <MutedText>{data.access_log}</MutedText>,
    llm_model: <LlmTest test={llmTest} />,
  };

  function update(key: SettingKey, value: string) {
    form.update(key, value);
    save.reset();
    if (key === "llm_url" || key === "llm_model") llmTest.reset();
  }

  function onSubmit(event: SubmitEvent) {
    event.preventDefault();
    save.mutate();
  }

  function renderField({ key, label, numeric, select }: FieldSpec) {
    const shared = {
      label,
      value: values[key],
      help: <HelpButton title={label} help={FIELD_HELP[key]} defaultText={`Default: ${data.defaults[key]}`} />,
      onChange: (value: string) => {
        update(key, value);
      },
    };
    return (
      <div key={key} className="space-y-2">
        {select ? (
          <SelectField {...shared} options={options[select]} description={descriptions[key]} />
        ) : (
          <Field {...shared} inputMode={numeric ? "numeric" : undefined} />
        )}
        {extras[key]}
      </div>
    );
  }

  // What each section shows after its fields.
  const content: Partial<Record<SettingsSectionId, ReactNode>> = {
    llm: <SecretRow name="llm_api_key" secrets={data.secrets} />,
    access: (
      <>
        <Passkeys />
        <McpTokens />
      </>
    ),
    notifications: <Notifications />,
    backup: (
      <>
        <Secrets secrets={data.secrets} />
        <ConfigFile />
      </>
    ),
  };
  const summaries: Partial<Record<SettingsSectionId, string>> = data.summary;

  function renderSection({ id, title }: (typeof SETTINGS_SECTIONS)[number]) {
    const fields = FIELDS.filter((field) => field.section === id);
    return (
      <CollapsibleSection
        key={id}
        title={title}
        summary={summaries[id]}
        unsaved={fields.some((field) => form.isChanged(field.key))}
        open={sections.isOpen(id)}
        onToggle={() => {
          sections.toggle(id);
        }}
      >
        {fields.map(renderField)}
        {content[id]}
      </CollapsibleSection>
    );
  }

  const inForm = (id: SettingsSectionId) => FIELDS.some((field) => field.section === id);

  return (
    <div className="space-y-4">
      <form id={FORM_ID} className="space-y-4" onSubmit={onSubmit}>
        {SETTINGS_SECTIONS.filter(({ id }) => inForm(id)).map(renderSection)}
      </form>
      {SETTINGS_SECTIONS.filter(({ id }) => !inForm(id)).map(renderSection)}
      <LeaveGuard when={form.changed} />
      {/* The last part of the page, so that it stays at the bottom of the window on all of the page.
          On a phone it stays above the bottom tab bar. */}
      <div className="sticky bottom-0 z-10 -mx-4 space-y-2 border-t bg-background/95 px-4 py-3 backdrop-blur max-md:bottom-tabbar">
        <FormError error={save.error} labels={LABELS} />
        <SaveActions
          form={FORM_ID}
          changed={form.changed}
          saving={save.isPending}
          saved={save.isSuccess}
          onDiscard={() => {
            form.discard();
            save.reset();
            llmTest.reset();
          }}
        />
      </div>
    </div>
  );
}
