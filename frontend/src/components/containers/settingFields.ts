// The settings of a container: the label and the section of each input. One form has all of them, but the API
// saves the health checks and the alerts apart.
import type { AlertConfig, AlertConfigIn, HealthConfigIn } from "@/api/types";
import type { ContainerSectionId } from "@/components/containers/sections";
import { type FormValues, keysOf, toFormValues } from "@/lib/draftForm";

export type HealthKey = keyof HealthConfigIn;
export type AlertKey = keyof AlertConfigIn;
export type ContainerSettingKey = HealthKey | AlertKey;

type Toggle = "alert_errors" | "alert_slow" | "alert_log_errors" | "alert_auth";
type NumberKey = Exclude<AlertKey, Toggle>;
type AlertSectionId = Extract<ContainerSectionId, "traffic" | "logs">;

/** The label of each input, also for the field errors of the API. The same health labels as on the Settings page. */
export const LABELS: Record<ContainerSettingKey, string> = {
  uptime_url: "Uptime check: URL",
  uptime_interval_minutes: "Uptime check: interval",
  uptime_failures: "Uptime check: failures before alert",
  crash_alert: "Crash alert",
  crash_wait_minutes: "Crash alert: wait (minutes)",
  alert_errors: "Server errors alert",
  alert_error_percent: "Server errors: limit (%)",
  alert_min_requests: "Server errors: minimum requests",
  alert_slow: "Slow responses alert",
  alert_p95_ms: "Slow responses: p95 limit (ms)",
  alert_auth: "Failed logins alert",
  alert_failed_logins: "Failed logins: limit in 10 min",
  alert_log_errors: "Error lines alert",
  alert_error_lines: "Error lines: limit in 10 min",
};

/** An alert with its numbers and the key of their placeholder (the preset value). */
export interface AlertSpec {
  toggle: Toggle;
  numbers: { key: NumberKey; default: keyof AlertConfig["defaults"] }[];
}

export const ALERTS: Record<AlertSectionId, AlertSpec[]> = {
  traffic: [
    {
      toggle: "alert_errors",
      numbers: [
        { key: "alert_error_percent", default: "error_percent" },
        { key: "alert_min_requests", default: "min_requests" },
      ],
    },
    { toggle: "alert_slow", numbers: [{ key: "alert_p95_ms", default: "p95_ms" }] },
    { toggle: "alert_auth", numbers: [{ key: "alert_failed_logins", default: "failed_logins" }] },
  ],
  logs: [{ toggle: "alert_log_errors", numbers: [{ key: "alert_error_lines", default: "error_lines" }] }],
};

const alertKeys = (alerts: AlertSpec[]): AlertKey[] =>
  alerts.flatMap(({ toggle, numbers }) => [toggle, ...numbers.map((item) => item.key)]);

export const HEALTH_KEYS: readonly HealthKey[] = [
  "uptime_url",
  "uptime_interval_minutes",
  "uptime_failures",
  "crash_alert",
  "crash_wait_minutes",
];
export const ALERT_KEYS: readonly AlertKey[] = [...alertKeys(ALERTS.traffic), ...alertKeys(ALERTS.logs)];

/** The inputs of each section of the form. */
export const SECTION_KEYS = {
  health: HEALTH_KEYS,
  traffic: alertKeys(ALERTS.traffic),
  logs: alertKeys(ALERTS.logs),
} satisfies Partial<Record<ContainerSectionId, readonly ContainerSettingKey[]>>;

/** The text of each alert input. An alert is on (an empty text) unless it is false. */
export function alertValues(config: AlertConfig): FormValues<AlertKey> {
  const values = toFormValues(ALERT_KEYS, config);
  for (const { toggle } of [...ALERTS.traffic, ...ALERTS.logs]) {
    values[toggle] = config[toggle] === false ? "false" : "";
  }
  return values;
}

/** The sections with one of these inputs, for example the inputs with an error. */
export function sectionsOf(keys: readonly string[]): ContainerSectionId[] {
  return keysOf(SECTION_KEYS).filter((id) => SECTION_KEYS[id].some((key) => keys.includes(key)));
}
