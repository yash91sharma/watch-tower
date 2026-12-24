// Flow 7: LLM off, Settings connection test, transient retry, LLM severity override,
// persistent failure notification + next-check recovery, and timeout fallback.
import { expect, type Page, test } from "@playwright/test";

import { clearPushAfterAll, useSession } from "../../helpers/admin";
import { changeSettings, expandSettings } from "../../helpers/settings";
import {
  addRelease,
  LLM_URL,
  pushMessages,
  setLlmFailNext,
  setLlmMode,
  usePushChannel,
} from "../../helpers/stack";

useSession();
clearPushAfterAll();

const CHANNEL = "flow7";

async function llmRequests(): Promise<number> {
  const response = await fetch(`${LLM_URL}/_control/requests`);
  return ((await response.json()) as { count: number }).count;
}

/** Click Check now and wait until the run ends (a new last run time, not running). */
async function checkNowAndWait(page: Page, timeout: number) {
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

test("with the LLM off, WT shows the notes and the keyword severity", async ({ page }) => {
  await changeSettings(page.request, { llm_url: null, llm_model: null });
  const before = await llmRequests();
  await addRelease("wt-e2e/old-b", "2.2.0", "## 2.2.0\n- A security fix");

  await checkNowAndWait(page, 60_000);

  await page.goto("/containers/wt_test_e2e_old_b");
  const update = page.getByRole("region", { name: "Update" });
  await expect(update.getByText("2.2.0", { exact: true })).toBeVisible();
  await expect(update.getByText("critical", { exact: true })).toBeVisible();
  await expect(update.getByTestId("release-notes")).toContainText("security fix");
  await expect(update.getByText("Fake LLM summary.")).toHaveCount(0);
  await expect(update.getByText("Update available - summary not available.")).toHaveCount(0);
  expect(await llmRequests()).toBe(before);
});

test("Settings Test connection checks the LLM in good and error modes", async ({ page }) => {
  await page.goto("/settings");
  await expandSettings(page);
  const testButton = page.getByRole("button", { name: "Test connection", exact: true });
  await expect(testButton).toBeDisabled();

  await page.getByLabel("LLM URL", { exact: true }).fill(LLM_URL);
  await page.getByLabel("LLM model", { exact: true }).fill("fake");
  await expect(testButton).toBeEnabled();

  await testButton.click();
  await expect(page.getByText(/^LLM connection works \(\d+ ms\)\.$/)).toBeVisible();

  await setLlmMode("error");
  try {
    await testButton.click();
    await expect(page.getByRole("alert")).toContainText("HTTP 500");
  } finally {
    await setLlmMode("good");
  }
});

test("a transient LLM error retries once after 5 s and succeeds", async ({ page }) => {
  await changeSettings(page.request, { llm_url: LLM_URL, llm_model: "fake" });
  const before = await llmRequests();
  await setLlmFailNext(1);
  try {
    await addRelease("wt-e2e/old-b", "2.3.0", "## 2.3.0\n- New dashboard");

    await checkNowAndWait(page, 60_000);

    await page.goto("/containers/wt_test_e2e_old_b");
    const update = page.getByRole("region", { name: "Update" });
    await expect(update.getByText("2.3.0", { exact: true })).toBeVisible();
    await expect(update.getByText("normal", { exact: true })).toBeVisible();
    await expect(update.getByText("Routine changes only.")).toBeVisible();
    await expect(update.getByText("Fake LLM summary.")).toBeVisible();
    expect(await llmRequests()).toBe(before + 2);
  } finally {
    await setLlmFailNext(0);
  }
});

test("the LLM decides severity even when notes mention security", async ({ page }) => {
  await changeSettings(page.request, { llm_url: LLM_URL, llm_model: "fake" });
  await addRelease("wt-e2e/old-b", "2.4.0", "## 2.4.0\n- No security issues found in this release.");

  await checkNowAndWait(page, 60_000);

  await page.goto("/containers/wt_test_e2e_old_b");
  const update = page.getByRole("region", { name: "Update" });
  await expect(update.getByText("2.4.0", { exact: true })).toBeVisible();
  await expect(update.getByText("normal", { exact: true })).toBeVisible();
  await expect(update.getByText("Fake LLM summary.")).toBeVisible();
});

test("persistent LLM failure notifies summary not available and recovers on the next check", async ({ page }) => {
  await usePushChannel(page.request, CHANNEL);
  await changeSettings(page.request, { llm_url: LLM_URL, llm_model: "fake" });
  await setLlmMode("error");
  try {
    await addRelease("wt-e2e/old-b", "2.5.0", "## 2.5.0\n- Faster startup");

    await checkNowAndWait(page, 60_000);

    await expect.poll(() => pushMessages(CHANNEL), { timeout: 30_000 }).toHaveLength(1);
    const [message] = await pushMessages(CHANNEL);
    expect(message?.body).toBe("Update available - summary not available");

    await page.goto("/containers/wt_test_e2e_old_b");
    const update = page.getByRole("region", { name: "Update" });
    await expect(update.getByText("2.5.0", { exact: true })).toBeVisible();
    await expect(update.getByText("Update available - summary not available.")).toBeVisible();
    await expect(update.getByText("Fake LLM summary.")).toHaveCount(0);
  } finally {
    await setLlmMode("good");
  }

  await checkNowAndWait(page, 60_000);
  await page.goto("/containers/wt_test_e2e_old_b");
  const recovered = page.getByRole("region", { name: "Update" });
  await expect(recovered.getByText("Fake LLM summary.")).toBeVisible();
  await expect(recovered.getByText("Routine changes only.")).toBeVisible();
  await expect(recovered.getByText("Update available - summary not available.")).toHaveCount(0);
});

test("with an LLM that times out, WT shows summary not available and keyword severity", async ({ page }) => {
  // WT waits 60 s, retries after 5 s, and waits 60 s (~125 s total).
  test.setTimeout(240_000);
  await changeSettings(page.request, { llm_url: LLM_URL, llm_model: "fake" });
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
