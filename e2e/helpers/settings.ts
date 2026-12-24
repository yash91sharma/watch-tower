// WT settings through the API, with the session of the page (logged in).
import type { APIRequestContext, Page } from "@playwright/test";

/** Change some settings. The other settings keep their values. */
export async function changeSettings(request: APIRequestContext, values: Record<string, unknown>): Promise<void> {
  const current = (await (await request.get("/api/settings")).json()) as { values: Record<string, unknown> };
  const response = await request.put("/api/settings", { data: { ...current.values, ...values } });
  if (!response.ok()) throw new Error(`PUT /api/settings: ${String(response.status())} ${await response.text()}`);
}

/** Expand all sections of the open Settings page. The browser keeps them open for the next visits. */
export async function expandSettings(page: Page): Promise<void> {
  await page.getByRole("button", { name: "Expand all" }).click();
}
