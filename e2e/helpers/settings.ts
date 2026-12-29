// WT settings through the API, with the session of the page (logged in).
import type { APIRequestContext, Page } from "@playwright/test";

/**
 * No alerts. A real alert sends a push, asks the LLM and shows a banner. WT looks for alerts each
 * minute, so it can come in the middle of a test. The alerts are off in flows 1 to 13 (these count
 * push messages and LLM requests) and for the screenshots.
 */
export const ALERTS_OFF = { alert_preset: "off", traffic_alert_preset: "off" };
/** The default alerts. wt_test_e2e_json always gets one: it writes an error line each second. */
export const ALERTS_ON = { alert_preset: "medium", traffic_alert_preset: "medium" };

/**
 * Change some settings. The other settings keep their values. Do not use it in 2 parallel specs:
 * WT saves all settings at once, so one change can undo the other.
 */
export async function changeSettings(request: APIRequestContext, values: Record<string, unknown>): Promise<void> {
  const current = (await (await request.get("/api/settings")).json()) as { values: Record<string, unknown> };
  const response = await request.put("/api/settings", { data: { ...current.values, ...values } });
  if (!response.ok()) throw new Error(`PUT /api/settings: ${String(response.status())} ${await response.text()}`);
}

/** Expand all sections of the open Settings or container page. The browser keeps them open for the next visits. */
export async function expandSettings(page: Page): Promise<void> {
  await page.getByRole("button", { name: "Expand all" }).click();
}
