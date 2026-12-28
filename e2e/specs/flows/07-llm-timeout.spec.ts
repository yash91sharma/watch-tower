// Flow 7, timeout: the LLM gives no answer in time. WT really waits, so this file runs at the
// same time as other flows (the project flows-waits). Only its update check uses the slow LLM.
import { expect, test } from "@playwright/test";

import { useSession } from "../../helpers/admin";
import { checkNowAndWait } from "../../helpers/checks";
import { addRelease, setLlmMode } from "../../helpers/stack";

useSession();

test("with an LLM that times out, WT shows summary not available and keyword severity", async ({ page }) => {
  // WT waits 60 s, retries after 5 s, and waits 60 s (~125 s total).
  test.setTimeout(240_000);
  // The tests of 07-llm-fallback set the LLM. Do not change the settings here: 08-health does.
  await setLlmMode("slow");
  try {
    await addRelease("wt-e2e/old-a", "1.3.0", "## 1.3.0\n- Another security fix");

    await checkNowAndWait(page, 180_000);

    await page.goto("/containers/wt_test_e2e_old_a");
    const update = page.getByRole("region", { name: "Update" });
    await expect(update.getByText("1.3.0", { exact: true })).toBeVisible();
    await expect(update.getByText("critical", { exact: true })).toBeVisible();
    await expect(update.getByText("Update available - summary not available.")).toBeVisible();
    await expect(update.getByTestId("release-notes")).toContainText("security fix");
    await expect(update.getByText("Fake LLM summary.")).toHaveCount(0);
  } finally {
    await setLlmMode("good");
  }
});
