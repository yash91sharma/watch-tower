// The color of the log levels: the tint and the bar on the left. The rows and the legend use it.
import type { LevelGroup } from "@/lib/logs";

export const LEVEL_TINTS: Partial<Record<LevelGroup, string>> = {
  Error: "border-log-error-bar bg-log-error",
  Warning: "border-log-warning-bar bg-log-warning",
};
