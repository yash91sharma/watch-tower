// The expandable sections of the Settings page, in page order. The browser keeps the open ones in localStorage.
export const SETTINGS_SECTIONS = [
  { id: "alerts", title: "Alerts" },
  { id: "health", title: "Health check defaults" },
  { id: "checks", title: "Checks" },
  { id: "llm", title: "LLM" },
  { id: "access", title: "Login and access" },
  { id: "notifications", title: "Notifications" },
  { id: "backup", title: "Secrets and backup" },
] as const;

export type SettingsSectionId = (typeof SETTINGS_SECTIONS)[number]["id"];

export const SETTINGS_OPEN_KEY = "wt.settingsOpen";
