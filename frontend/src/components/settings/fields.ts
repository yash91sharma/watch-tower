// The form fields of the Settings page: the label, the section and the kind of input of each field.
import type { Settings } from "@/api/types";
import type { SettingsSectionId } from "@/components/settings/sections";
import { keysOf } from "@/lib/draftForm";

export type SettingKey = keyof Settings;

/** The values of a select. The API gives them (SettingsBody), or On and Off. */
export type SelectKind = "intervals" | "presets" | "traffic" | "uptime" | "onoff";

export interface FieldSpec {
  key: SettingKey;
  label: string;
  section: SettingsSectionId;
  numeric?: boolean;
  select?: SelectKind;
}

// In page order. The type makes sure that each setting has a field: a save sends all of them.
const SPECS: Record<SettingKey, Omit<FieldSpec, "key">> = {
  alert_preset: { label: "System alerts", section: "alerts", select: "presets" },
  traffic_alert_preset: { label: "Traffic and log alerts", section: "alerts", select: "traffic" },
  uptime_interval_minutes: { label: "Uptime check: interval", section: "health", select: "uptime" },
  uptime_failures: { label: "Uptime check: failures before alert", section: "health", numeric: true },
  crash_alert: { label: "Crash alert", section: "health", select: "onoff" },
  crash_wait_minutes: { label: "Crash alert: wait (minutes)", section: "health", numeric: true },
  restart_count: { label: "Restart loop: restarts", section: "health", numeric: true },
  restart_window_minutes: { label: "Restart loop: window (minutes)", section: "health", numeric: true },
  check_interval_hours: { label: "Check interval (hours)", section: "checks", numeric: true },
  metrics_interval_seconds: { label: "Metrics interval (seconds)", section: "checks", select: "intervals" },
  llm_url: { label: "LLM URL", section: "llm" },
  llm_model: { label: "LLM model", section: "llm" },
};

export const FIELDS: readonly FieldSpec[] = keysOf(SPECS).map((key) => ({ key, ...SPECS[key] }));

/** The label of each field, for the field errors of the API. */
export const LABELS: Record<string, string> = Object.fromEntries(FIELDS.map(({ key, label }) => [key, label]));
