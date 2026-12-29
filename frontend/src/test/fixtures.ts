// Test data in the API shapes.
import type {
  AlertConfig,
  ContainerDetail,
  ContainerOut,
  ContainerUsage,
  GroupUsage,
  HealthConfig,
  History,
  LogRecord,
  McpTokensState,
  NotificationsOut,
  Overview,
  PasskeyState,
  PushState,
  SettingsOut,
  Sparklines,
  VmOut,
} from "@/api/types";
import type { LogLine } from "@/lib/logs";

/** A running, healthy container with no update. */
export function container(fields: Partial<ContainerOut> = {}): ContainerOut {
  return {
    name: "web",
    state: "running",
    health: "healthy",
    health_label: "healthy",
    image: "nginx",
    tag: "1.27.0",
    status: "up to date",
    status_label: "up to date",
    status_detail: null,
    latest_version: "1.27.0",
    latest_url: "https://github.com/nginx/nginx/releases/tag/1.27.0",
    severity: null,
    release_source: "nginx/nginx",
    source_confirmed: true,
    ...fields,
  };
}

/** The health config of a container with no overrides (the Settings defaults). */
export function healthConfig(fields: Partial<HealthConfig> = {}): HealthConfig {
  return {
    uptime_url: null,
    uptime_interval_minutes: null,
    uptime_failures: null,
    crash_alert: null,
    crash_wait_minutes: null,
    interval_options: [
      { minutes: null, label: "Default (6 h)" },
      { minutes: 30, label: "30 min" },
      { minutes: 60, label: "1 h" },
      { minutes: 360, label: "6 h" },
      { minutes: 720, label: "12 h" },
      { minutes: 1440, label: "24 h" },
    ],
    failures_default_label: "Default (3)",
    crash_alert_options: [
      { value: null, label: "Default (on)" },
      { value: true, label: "On" },
      { value: false, label: "Off" },
    ],
    crash_wait_default_label: "Default (5 min)",
    summary: "No uptime check · Crash alert on",
    ...fields,
  };
}

/** The alert settings of an app: no overrides, the Medium preset. */
export function alertConfig(fields: Partial<AlertConfig> = {}): AlertConfig {
  return {
    alert_errors: null,
    alert_slow: null,
    alert_log_errors: null,
    alert_auth: null,
    alert_error_percent: null,
    alert_min_requests: null,
    alert_p95_ms: null,
    alert_error_lines: null,
    alert_failed_logins: null,
    defaults: {
      error_percent: "Default (10%)",
      min_requests: "Default (20)",
      p95_ms: "Default (3× normal, at least 1.0 s)",
      error_lines: "Default (20, and 5× normal)",
      failed_logins: "Default (50, and 5× normal)",
    },
    note: null,
    traffic_summary: "Errors on · Slow on · Logins on",
    log_summary: "Error lines on",
    ...fields,
  };
}

/** The container detail: no update, no events and no uptime check. */
export function containerDetail(fields: Partial<ContainerDetail> = {}): ContainerDetail {
  return {
    ...container(),
    update: null,
    events: [],
    health_config: healthConfig(),
    uptime: null,
    alert_config: alertConfig(),
    source_summary: "nginx/nginx · confirmed",
    ...fields,
  };
}

/** The settings: defaults, only the push token set. */
export function settingsOut(): SettingsOut {
  return {
    values: {
      check_interval_hours: 24,
      restart_count: 3,
      restart_window_minutes: 10,
      llm_url: null,
      llm_model: null,
      metrics_interval_seconds: 10,
      alert_preset: "medium",
      traffic_alert_preset: "medium",
      uptime_interval_minutes: 360,
      uptime_failures: 3,
      crash_alert: true,
      crash_wait_minutes: 5,
    },
    secrets: { github_token: "not set", push_token: "set", llm_api_key: "not set", secret_key: "not set" },
    metrics_intervals: [5, 10, 15, 30, 60],
    alert_presets: [
      { key: "off", label: "Off", description: "No resource anomaly alerts." },
      { key: "low", label: "Low", description: "Alerts only on severe load." },
      { key: "medium", label: "Medium", description: "Balanced home-lab alerts." },
      { key: "high", label: "High", description: "Sensitive alerts." },
    ],
    traffic_presets: [
      { key: "off", label: "Off", description: "No traffic or log alerts." },
      { key: "low", label: "Low", description: "Alerts only on large problems." },
      { key: "medium", label: "Medium", description: "Balanced alerts." },
      { key: "high", label: "High", description: "Sensitive alerts." },
    ],
    access_log: "No access log found. See the README.",
    defaults: {
      check_interval_hours: "24 h",
      restart_count: "3",
      restart_window_minutes: "10 min",
      llm_url: "Not set",
      llm_model: "Not set",
      metrics_interval_seconds: "10 s",
      alert_preset: "Medium",
      traffic_alert_preset: "Medium",
      uptime_interval_minutes: "6 h",
      uptime_failures: "3",
      crash_alert: "On",
      crash_wait_minutes: "5 min",
    },
    summary: {
      alerts: "System: Medium · Traffic: Medium",
      health: "Uptime every 6 h · Crash alert on",
      checks: "Updates every 24 h · Metrics every 10 s",
      llm: "Not set",
      backup: "1 of 3 secrets set",
    },
    uptime_intervals: [
      { minutes: 30, label: "30 min" },
      { minutes: 60, label: "1 h" },
      { minutes: 360, label: "6 h" },
      { minutes: 720, label: "12 h" },
      { minutes: 1440, label: "24 h" },
    ],
  };
}

/** Empty notification history. */
export function notificationsOut(fields: Partial<NotificationsOut> = {}): NotificationsOut {
  return { unread_count: 0, items: [], ...fields };
}

/** Web Push state: VAPID key and no subscribed devices. */
export function pushStateOut(fields: Partial<PushState> = {}): PushState {
  return {
    vapid_public_key: "SGVsbG8tX34",
    subscriptions: [],
    ...fields,
  };
}

/** Passkey state: domain RP ID, valid Base64URL user ID and no saved passkeys. */
export function passkeyStateOut(fields: Partial<PasskeyState> = {}): PasskeyState {
  return {
    rp_id: "localhost",
    user_id: "MDEyMzQ1Njc4OWFiY2RlZg",
    passkeys: [],
    ...fields,
  };
}

/** MCP token state: default /mcp endpoint and no saved tokens. */
export function mcpTokensOut(fields: Partial<McpTokensState> = {}): McpTokensState {
  return {
    endpoint_path: "/mcp",
    tokens: [],
    ...fields,
  };
}

/** The current values of a running container. */
export function containerUsage(fields: Partial<ContainerUsage> = {}): ContainerUsage {
  return {
    name: "web",
    state: "running",
    health: "healthy",
    health_label: "healthy",
    cpu_label: "9.1% (1.0 core)",
    mem_label: "1.0 / 8.0 GiB",
    mem_used_label: "1.0 GiB",
    network_label: "In 1.2 KiB/s, out 300 B/s",
    disk_io_label: "Read 0 B/s, write 4.0 KiB/s",
    ...fields,
  };
}

/** A group with one container. */
export function groupUsage(fields: Partial<GroupUsage> = {}): GroupUsage {
  return {
    label: "site",
    cpu_label: "9.1% (1.0 core)",
    mem_label: "1.0 GiB",
    containers: [containerUsage()],
    ...fields,
  };
}

/** The current values of the Docker VM. */
export function vmOut(fields: Partial<VmOut> = {}): VmOut {
  return {
    cpu_percent: 25,
    cpu_label: "25% (2.8 cores)",
    mem_percent: 40,
    mem_label: "3.2 / 8.0 GiB",
    containers_mem_label: "2.1 GiB",
    swap_percent: 5,
    swap_label: "0.2 / 4.0 GiB",
    disk_percent: 48,
    disk_label: "217.0 / 461.0 GiB",
    disk_io_label: "Read 12.0 KiB/s, write 48.0 KiB/s",
    network_label: "In 1.2 KiB/s, out 300 B/s",
    load_label: "0.52 / 0.40 / 0.35",
    uptime_label: "3 d 4 h",
    ...fields,
  };
}

/** The overview: the VM, one group with one container. */
export function overview(fields: Partial<Overview> = {}): Overview {
  return {
    vm: vmOut(),
    counts: { apps_label: "1 app", containers_label: "1 running of 1 containers" },
    groups: [groupUsage()],
    ranges: [
      { key: "1h", label: "1 hour" },
      { key: "6h", label: "6 hours" },
      { key: "24h", label: "24 hours" },
      { key: "7d", label: "7 days" },
      { key: "30d", label: "30 days" },
    ],
    active_alerts: [],
    breakdown: {
      cpu: [{ key: "app:site", label: "site", value_label: "9.1% (1.0 core)", share_percent: 100, kind: "app", path: "/apps?group=site" }],
      memory: [{ key: "app:site", label: "site", value_label: "1.0 GiB", share_percent: 100, kind: "app", path: "/apps?group=site" }],
      disk_io: [],
      requests: [],
      errors: [],
    },
    traffic: null,
    ...fields,
  };
}

/** Sparklines of the container "web": 60 slots, values in the last 2. */
export function sparklines(): Sparklines {
  const line = { cpu: [...Array<null>(58).fill(null), 1, 2], mem: [...Array<null>(58).fill(null), 100, 200] };
  return { containers: { web: line } };
}

/** A history with 2 slots and one CPU chart. */
export function history(fields: Partial<History> = {}): History {
  return {
    range: "1h",
    times: [1767225600, 1767225660],
    charts: [
      {
        key: "cpu",
        title: "CPU",
        unit: "percent",
        max: 100,
        series: [{ key: "cpu", label: "CPU", values: [1, null] }],
        stacked: false,
        note: null,
      },
    ],
    empty_label: null,
    markers: [],
    ...fields,
  };
}

/** A log record of the API. The message is the text, if the test gives no message. */
export function logRecord(overrides: Partial<LogRecord> = {}): LogRecord {
  const text = overrides.text ?? "line";
  return {
    time: null,
    stream: "stdout",
    level: null,
    group: "Other",
    message: text,
    fields: {},
    summary: "",
    continues: false,
    ...overrides,
    text,
  };
}

/** A log line of the browser: a record with an id. */
export function logLine({ id = 0, ...overrides }: Partial<LogLine> = {}): LogLine {
  return { id, ...logRecord(overrides) };
}
