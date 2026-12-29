// Flow 4 (task 16.9): the release source comes from the image label. The admin confirms it
// or edits it. The value stays after a reload.
import { expect, type Page, test } from "@playwright/test";

import { useSession } from "../../helpers/admin";
import { expandSettings } from "../../helpers/settings";

useSession();

/** Open the page of a container and its settings sections. The browser keeps them open after a reload. */
async function openSource(page: Page, path: string): Promise<void> {
  await page.goto(path);
  await expandSettings(page);
}

const source = (page: Page) => page.getByRole("region", { name: "Release source" });

test("the label value shows as not confirmed until the admin confirms it", async ({ page }) => {
  await openSource(page, "/containers/wt_test_e2e_old_a");
  await expect(source(page).getByText("wt-e2e/old-a", { exact: true })).toBeVisible();
  await expect(source(page).getByText("not confirmed", { exact: true })).toBeVisible();

  await source(page).getByRole("button", { name: "Confirm", exact: true }).click();

  await expect(source(page).getByText("not confirmed", { exact: true })).toHaveCount(0);
  await page.reload();
  await expect(source(page).getByText("wt-e2e/old-a", { exact: true })).toBeVisible();
  await expect(source(page).getByText("not confirmed", { exact: true })).toHaveCount(0);
});

test("the admin edits the source with a GitHub URL", async ({ page }) => {
  await openSource(page, "/containers/wt_test_e2e_old_b");
  await source(page).getByRole("button", { name: "Edit" }).click();
  const input = source(page).getByLabel("GitHub or Docker Hub URL");
  await expect(input).toHaveValue("wt-e2e/old-b");

  await input.fill("https://github.com/wt-e2e/old-b.git");
  await source(page).getByRole("button", { name: "Save", exact: true }).click();

  await expect(source(page).getByText("wt-e2e/old-b", { exact: true })).toBeVisible();
  await expect(source(page).getByText("not confirmed", { exact: true })).toHaveCount(0);
  await page.reload();
  await expect(source(page).getByText("wt-e2e/old-b", { exact: true })).toBeVisible();
});

test("a bad value shows the field error and changes nothing", async ({ page }) => {
  await openSource(page, "/containers/wt_test_e2e_healthy");
  await expect(source(page).getByText("No release source", { exact: true })).toBeVisible();
  await source(page).getByRole("button", { name: "Edit" }).click();

  await source(page).getByLabel("GitHub or Docker Hub URL").fill("not a repo");
  await source(page).getByRole("button", { name: "Save", exact: true }).click();

  await expect(source(page).getByRole("alert")).toContainText("source: Give a GitHub or Docker Hub URL");
  await page.reload();
  await expect(source(page).getByText("No release source", { exact: true })).toBeVisible();
});

test("the (i) button shows what to enter", async ({ page }, testInfo) => {
  await openSource(page, "/containers/wt_test_e2e_healthy");

  await source(page).getByRole("button", { name: "What to enter" }).click();

  const help = page.getByRole("dialog", { name: "What to enter" });
  await expect(help).toContainText("https://github.com/immich-app/immich");
  await expect(help).toContainText("https://hub.docker.com/r/searxng/searxng");
  await page.screenshot({ path: testInfo.outputPath("source-help.png") });
  await page.keyboard.press("Escape");
  await expect(help).toHaveCount(0);
});
