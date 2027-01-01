// Flow 8 (task 16.13): docker exec makes the test containers fail (see
// fakes/containers/README.md). Unhealthy, restart loop, each recovery and an out-of-memory
// kill send one Web Push message. The restart window M is 1 minute, so the loop recovery comes fast.
import { expect, test } from "@playwright/test";

import { clearPushAfterAll, useSession } from "../../helpers/admin";
import { changeSettings } from "../../helpers/settings";
import { docker, pushMessages, usePushChannel } from "../../helpers/stack";

useSession();
clearPushAfterAll();

const CHANNEL = "flow8";

async function titles(): Promise<string[]> {
  // The LLM timeout flow runs at the same time. It can send the push of its update here.
  return (await pushMessages(CHANNEL)).map((message) => message.title).filter((title) => !title.startsWith("Update: "));
}

test.beforeAll(() => {
  // Start healthy, also after a failed run.
  docker("exec", "wt_test_e2e_unhealthy", "touch", "/tmp/ok");
  docker("exec", "wt_test_e2e_restart", "rm", "-f", "/tmp/crash", "/tmp/oom");
});

test("unhealthy and the recovery send one message each", async ({ page }) => {
  await usePushChannel(page.request, CHANNEL);
  await changeSettings(page.request, {
    restart_window_minutes: 1,
  });

  docker("exec", "wt_test_e2e_unhealthy", "rm", "/tmp/ok");
  await expect.poll(titles, { timeout: 30_000 }).toContain("wt_test_e2e_unhealthy is unhealthy");
  await page.goto("/containers/wt_test_e2e_unhealthy");
  await expect(page.getByText("unhealthy", { exact: true })).toBeVisible();
  // The home page shows it too, in the row and in the header of the group.
  await page.goto("/");
  const group = page.getByRole("region", { name: "wt_test_e2e", exact: true });
  await expect(group.getByRole("row", { name: /wt_test_e2e_unhealthy/ }).getByText("unhealthy", { exact: true })).toBeVisible();
  await expect(group.getByText("1 unhealthy")).toBeVisible();
  await page.goto("/containers/wt_test_e2e_unhealthy");

  docker("exec", "wt_test_e2e_unhealthy", "touch", "/tmp/ok");
  await expect.poll(titles, { timeout: 30_000 }).toContain("wt_test_e2e_unhealthy is healthy again");

  expect(await titles()).toEqual(["wt_test_e2e_unhealthy is unhealthy", "wt_test_e2e_unhealthy is healthy again"]);
  await page.reload();
  const events = page.getByRole("region", { name: "Events (last 30 days)" });
  await expect(events.getByRole("listitem")).toHaveText([/Healthy again$/, /Unhealthy$/]);
});

test("a restart loop and its end send one message each", async () => {
  test.setTimeout(240_000);
  const before = (await titles()).length;

  // The app exits now and on the next 2 starts (restart: on-failure).
  docker("exec", "wt_test_e2e_restart", "sh", "-c", "echo 3 > /tmp/crash");
  await expect.poll(titles, { timeout: 60_000 }).toContain("wt_test_e2e_restart restarts in a loop");
  // No restart in M = 1 minute: the loop ends.
  await expect.poll(titles, { timeout: 150_000, intervals: [5000] }).toContain("wt_test_e2e_restart does not restart now");

  expect((await titles()).slice(before)).toEqual([
    "wt_test_e2e_restart restarts in a loop",
    "wt_test_e2e_restart does not restart now",
  ]);
});

test("an out-of-memory kill sends one message, also when Docker starts the container again", async ({ page }) => {
  const before = (await titles()).length;
  const state = () => docker("inspect", "-f", "{{.RestartCount}} {{.State.Status}}", "wt_test_e2e_restart").trim();
  const restarts = Number(state().split(" ")[0]);

  docker("exec", "wt_test_e2e_restart", "touch", "/tmp/oom");
  await expect.poll(titles, { timeout: 30_000 }).toContain("wt_test_e2e_restart ran out of memory");
  await expect.poll(state, { timeout: 30_000 }).toBe(`${String(restarts + 1)} running`);
  // A second kill in the same hour sends no message.
  docker("exec", "wt_test_e2e_restart", "touch", "/tmp/oom");
  await expect.poll(state, { timeout: 30_000 }).toBe(`${String(restarts + 2)} running`);
  await page.waitForTimeout(5000);

  expect((await titles()).slice(before)).toEqual(["wt_test_e2e_restart ran out of memory"]);
  await page.goto("/containers/wt_test_e2e_restart");
  const events = page.getByRole("region", { name: "Events (last 30 days)" });
  // WT also saves the 2 stops as crashes (newest first), with no message.
  const items = events.getByRole("listitem");
  await expect(items.nth(0)).toHaveText(/Crashed and started again$/);
  await expect(items.nth(1)).toHaveText(/Crashed and started again$/);
  await expect(items.nth(2)).toHaveText(/Out of memory$/);
});
