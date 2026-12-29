// Flow 10 (task 16.15): change settings, export, delete the DB, restart WT, set up again,
// import the file, export again: the same file.
import { readFileSync } from "node:fs";

import { expect, type Page, test } from "@playwright/test";

import { setUp, useSession } from "../../helpers/admin";
import { expandSettings } from "../../helpers/settings";
import { deleteWtData } from "../../helpers/stack";

useSession();

interface ExportPayload {
  format_version: number;
  settings: Record<string, unknown>;
  containers: { name: string; release_source: string | null; source_confirmed: boolean }[];
}

// Ignore ephemeral containers that other host Docker projects start or stop mid-test.
function normalizeExport(text: string): ExportPayload {
  const parsed = JSON.parse(text) as ExportPayload;
  return {
    ...parsed,
    containers: parsed.containers.filter((item) => item.name.startsWith("wt_test_e2e_")),
  };
}

async function exportFile(page: Page): Promise<{ name: string; text: string }> {
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("button", { name: "Export", exact: true }).click(),
  ]);
  return { name: download.suggestedFilename(), text: readFileSync(await download.path(), "utf8") };
}

test("export, a new install and an import give the same file", async ({ context, page }) => {
  await page.goto("/settings");
  await expandSettings(page);
  await page.getByLabel("Check interval (hours)", { exact: true }).fill("12");
  await page.getByLabel("LLM model", { exact: true }).fill("fake-e2e");
  // 5 s: the metrics flow (14) then gets its values fast.
  await page.getByLabel("Metrics interval (seconds)", { exact: true }).selectOption("5");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  // Exact: the page can also show "No passkeys saved.".
  await expect(page.getByText("Saved.", { exact: true })).toBeVisible();

  const first = await exportFile(page);
  expect(first.name).toMatch(/^wt-config-\d{4}-\d{2}-\d{2}\.json$/);
  expect(first.text).toContain('"check_interval_hours":12');
  expect(first.text).toContain('"metrics_interval_seconds":5');
  expect(first.text).not.toMatch(/token|api_key|password/i);

  await deleteWtData();
  await context.setExtraHTTPHeaders({});
  await page.goto("/");
  await expect(page).toHaveURL(/\/setup$/);
  await setUp(page);

  await page.getByRole("link", { name: "Settings" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Settings" })).toBeVisible();
  await expandSettings(page);
  await page.getByLabel("Config file").setInputFiles({ name: "wt.json", mimeType: "application/json", buffer: Buffer.from(first.text) });
  await expect(page.getByText(/^\d+ settings, /)).toBeVisible();
  await page.getByRole("button", { name: "Import", exact: true }).click();
  await expect(page.getByText("Imported.")).toBeVisible();
  await expect(page.getByLabel("Check interval (hours)", { exact: true })).toHaveValue("12");

  const second = await exportFile(page);
  expect(normalizeExport(second.text)).toEqual(normalizeExport(first.text));
});
