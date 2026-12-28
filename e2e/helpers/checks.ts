// The update check of all containers ("Check now" on the Apps page).
import { expect, type Page } from "@playwright/test";

/** Click Check now and wait until the run ends (a new last run time, not running). */
export async function checkNowAndWait(page: Page, timeout: number) {
  const status = async () =>
    (await (await page.request.get("/api/checks/status")).json()) as { running: boolean; last_run: string | null };
  const before = (await status()).last_run;
  await page.goto("/apps");
  await page.getByRole("button", { name: "Check now", exact: true }).click();
  await expect
    .poll(
      async () => {
        const now = await status();
        return !now.running && now.last_run !== before;
      },
      { timeout },
    )
    .toBe(true);
}
