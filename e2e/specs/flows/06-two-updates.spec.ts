// Flow 6 (task 16.11): new releases for two containers in one run, one with "CVE-" in the
// notes. Web Push gets one digest with high urgency.
import { expect, test } from "@playwright/test";

import { useSession, withSessionRequest } from "../../helpers/admin";
import { changeSettings } from "../../helpers/settings";
import { addRelease, clearPushSubscriptions, LLM_URL, pushMessages, usePushChannel } from "../../helpers/stack";

useSession();

const CHANNEL = "flow6";

test.afterAll(async ({ browser }) => {
  await withSessionRequest(browser, clearPushSubscriptions);
});

test("two updates give one digest with high urgency", async ({ page }) => {
  await usePushChannel(page.request, CHANNEL);
  await changeSettings(page.request, {
    llm_url: LLM_URL,
    llm_model: "fake",
  });
  await addRelease("wt-e2e/old-a", "1.2.0", "## 1.2.0\n- Fix CVE-2026-1234");
  await addRelease("wt-e2e/old-b", "2.1.0", "## 2.1.0\n- New API");

  await page.goto("/apps");
  await page.getByRole("button", { name: "Check now", exact: true }).click();

  await expect.poll(() => pushMessages(CHANNEL), { timeout: 60_000 }).toHaveLength(1);
  const [digest] = await pushMessages(CHANNEL);
  expect(digest?.title).toBe("2 updates");
  expect(digest?.urgency).toBe("high");
  expect(digest?.path).toBe("/apps");

  // The list shows both updates, the CVE one as critical.
  await page.reload();
  const group = page.getByRole("region", { name: "wt_test_e2e" });
  const row = (name: string) => group.getByRole("row").filter({ has: page.getByRole("link", { name }) });
  await expect(row("wt_test_e2e_old_a").getByRole("cell")).toHaveText([
    "wt_test_e2e_old_a",
    "running",
    "healthy",
    // CPU and memory change at each poll.
    /./,
    /./,
    "1.0.0 → 1.2.0",
    // One badge shows the update and its severity.
    "critical update",
  ]);
  await expect(row("wt_test_e2e_old_b").getByRole("cell").nth(6)).toHaveText("update available");
});
