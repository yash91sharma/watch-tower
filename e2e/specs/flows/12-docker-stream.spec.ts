// Flow 12 (task 16.17): the socket proxy stops, so the Docker stream of WT stops. The banner
// shows, then the UI recovers when the proxy is back. WT sends no (false) push message.
import { expect, test } from "@playwright/test";

import { useSession, withSessionRequest } from "../../helpers/admin";
import { changeSettings } from "../../helpers/settings";
import { clearPushSubscriptions, docker, pushMessages, usePushChannel } from "../../helpers/stack";

useSession();

const CHANNEL = "flow12";
const PROXY = "wt_test_e2e_socket_proxy";
const BANNER = "Docker is not connected. The data can be old.";

test.afterAll(async ({ browser }) => {
  docker("start", PROXY);
  await withSessionRequest(browser, async (request) => {
    await changeSettings(request, { alert_preset: "medium", traffic_alert_preset: "medium" });
    await clearPushSubscriptions(request);
  });
});

test("the banner shows while Docker is not connected, then the UI recovers", async ({ page }) => {
  // Turn off the resource, traffic and log alerts, so that the host does not send a real alert during this check.
  await changeSettings(page.request, { alert_preset: "off", traffic_alert_preset: "off" });
  await usePushChannel(page.request, CHANNEL);
  await page.goto("/apps");
  const group = page.getByRole("region", { name: "wt_test_e2e" });
  await expect(group.getByRole("link", { name: "wt_test_e2e_healthy", exact: true })).toBeVisible();

  docker("stop", PROXY);
  await expect(page.getByRole("status")).toHaveText(BANNER, { timeout: 30_000 });

  docker("start", PROXY);
  await expect(page.getByRole("status")).toHaveCount(0, { timeout: 60_000 });
  await expect(group.getByRole("link", { name: "wt_test_e2e_healthy", exact: true })).toBeVisible();

  // Give WT time to send a (false) message after the new container list.
  await page.waitForTimeout(5000);
  expect(await pushMessages(CHANNEL)).toEqual([]);
});
