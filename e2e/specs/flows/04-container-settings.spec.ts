// Flow 4: the settings sections of a container. One Save bar saves the health checks and the alerts. It shows
// only when there are changes, and it stays in view on all of the page.
import { expect, type Page, test } from "@playwright/test";

import { useSession } from "../../helpers/admin";
import { expandSettings } from "../../helpers/settings";

useSession();

const failures = (page: Page) => page.getByLabel("Uptime check: failures before alert", { exact: true });
const errorLines = (page: Page) => page.getByLabel("Error lines: limit in 10 min", { exact: true });
const save = (page: Page) => page.getByRole("button", { name: "Save", exact: true });

test("one Save saves the health checks and the alerts of a container", async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 427, height: 876 });
  await page.goto("/containers/wt_test_e2e_healthy");
  const logs = page.getByRole("region", { name: "Log alerts" });
  await expect(logs).toBeVisible();
  await expect(errorLines(page)).toBeHidden();
  await logs.scrollIntoViewIfNeeded();
  await page.screenshot({ path: testInfo.outputPath("closed.png") });

  await expandSettings(page);
  await expect(save(page)).toHaveCount(0);
  await failures(page).fill("2");
  await errorLines(page).fill("30");
  await page.screenshot({ path: testInfo.outputPath("unsaved.png") });
  await page.getByRole("heading", { level: 1 }).scrollIntoViewIfNeeded();
  await expect(save(page)).toBeInViewport();
  await save(page).click();
  await expect(page.getByText("Saved.", { exact: true })).toBeVisible();

  // The browser keeps the sections open after a reload.
  await page.reload();
  await expect(failures(page)).toHaveValue("2");
  await expect(errorLines(page)).toHaveValue("30");

  // Back to the defaults for the next flows.
  await failures(page).fill("");
  await errorLines(page).fill("");
  await save(page).click();
  await expect(page.getByText("Saved.", { exact: true })).toBeVisible();
});

test("the link to add a release source opens its section", async ({ page }) => {
  await page.goto("/containers/wt_test_e2e_healthy");
  const edit = page.getByRole("region", { name: "Release source" }).getByRole("button", { name: "Edit" });
  await expect(edit).toBeHidden();

  await page.getByRole("link", { name: "Add a release source" }).click();

  await expect(edit).toBeInViewport();
});
