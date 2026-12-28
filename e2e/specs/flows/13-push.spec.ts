// Flow 13: Web Push notifications on Settings (enable device, test push, 502 error, 410
// auto-removal), the push queue and both script push paths (`POST /api/push/send` and `wt notify` CLI).
import { expect, test } from "@playwright/test";

import { clearPushAfterAll, useSession, withSessionRequest } from "../../helpers/admin";
import { answerDialog } from "../../helpers/dialog";
import { ALERTS_ON, changeSettings, expandSettings } from "../../helpers/settings";
import {
  BASE_URL,
  clearPushSubscriptions,
  createPushChannel,
  docker,
  PUSH_TOKEN,
  pushMessages,
  resetPush,
  setPushMode,
  WT,
} from "../../helpers/stack";

useSession();
clearPushAfterAll();
// The next flows do not count push messages or LLM requests: turn on the alerts (flow 1 turned them off).
test.afterAll(async ({ browser }) => {
  await withSessionRequest(browser, (request) => changeSettings(request, ALERTS_ON));
});

const CHANNEL = "flow13";

test("enable and remove device in UI, send test, run script push paths and prune expired 410 device", async ({ page, playwright }) => {
  await clearPushSubscriptions(page.request);
  await resetPush();
  const channel = await createPushChannel(CHANNEL);

  // Headless Chromium in the offline E2E network cannot reach Google FCM: wire PushManager
  // to the local RFC 8291/8292 push relay channel.
  await page.addInitScript((sub) => {
    let subscribed = false;
    const makeSub = () => ({
      endpoint: sub.endpoint,
      unsubscribe: () => {
        subscribed = false;
        return Promise.resolve(true);
      },
      toJSON: () => sub,
    });
    const fakeReg = {
      pushManager: {
        getSubscription: () => Promise.resolve(subscribed ? makeSub() : null),
        subscribe: () => {
          subscribed = true;
          return Promise.resolve(makeSub());
        },
      },
    };
    let permission: NotificationPermission = "default";
    Object.defineProperty(window, "PushManager", { configurable: true, value: {} });
    Object.defineProperty(window, "Notification", {
      configurable: true,
      value: {
        get permission() {
          return permission;
        },
        requestPermission: () => {
          permission = "granted";
          return Promise.resolve("granted");
        },
      },
    });
    Object.defineProperty(navigator, "serviceWorker", {
      configurable: true,
      value: {
        getRegistration: () => Promise.resolve(fakeReg),
        register: () => Promise.resolve(fakeReg),
        ready: Promise.resolve(fakeReg),
      },
    });
  }, channel);

  await page.goto("/settings");
  await expandSettings(page);
  const section = page.getByRole("region", { name: "Notifications" });
  await section.getByLabel("Device name").fill("Pixel 10 Pro");
  await section.getByRole("button", { name: "Enable on this device" }).click();
  await expect(section.getByText("This device")).toBeVisible();

  await section.getByRole("button", { name: "Remove Pixel 10 Pro" }).click();
  await answerDialog(page, "Remove");
  await expect(section.getByText("No devices subscribed.")).toBeVisible();

  await section.getByLabel("Device name").fill("Pixel 10 Pro");
  await section.getByRole("button", { name: "Enable on this device" }).click();
  await expect(section.getByText("This device")).toBeVisible();

  await section.getByRole("button", { name: "Send test notification" }).click();
  await expect(section.getByText("Test notification sent.")).toBeVisible();
  await expect.poll(() => pushMessages(CHANNEL)).toHaveLength(1);
  expect((await pushMessages(CHANNEL))[0]).toMatchObject({
    title: "WT test notification",
    path: "/settings",
    urgency: "high",
  });

  // Script path 1: CLI `docker exec wt wt notify`. It is a different process, so WT sends no event to
  // the page. The event of script path 2 then loads both notifications.
  const cliOut = docker(
    "exec",
    WT,
    "wt",
    "notify",
    "--title",
    "Nightly scrub",
    "--body",
    "ZFS pool healthy",
    "--priority",
    "high",
    "--path",
    "/",
  );
  expect(cliOut).toContain("Notification sent.");

  // Script path 2: HTTP POST /api/push/send with Bearer WT_PUSH_TOKEN (no session cookie).
  const scriptClient = await playwright.request.newContext({
    baseURL: BASE_URL,
    ignoreHTTPSErrors: true,
    storageState: { cookies: [], origins: [] },
  });
  try {
    const apiPush = await scriptClient.post("/api/push/send", {
      headers: { Authorization: `Bearer ${PUSH_TOKEN}` },
      data: {
        title: "Backup failed",
        body: "restic exited with code 1",
        priority: "high",
        path: "/apps",
      },
    });
    expect(apiPush.status()).toBe(204);
  } finally {
    await scriptClient.dispose();
  }

  const received = await pushMessages(CHANNEL);
  expect(received.map((item) => [item.title, item.urgency, item.path])).toEqual([
    ["WT test notification", "high", "/settings"],
    ["Nightly scrub", "high", "/"],
    ["Backup failed", "high", "/apps"],
  ]);

  // Header Notification Bell shows both real notifications (not the test push), marks read and clears them.
  const bell = page.getByRole("banner").getByRole("button", { name: /^Notifications/ });
  // The bell marks as new the unread notifications that the page has when it opens.
  await expect(bell).toHaveAccessibleName("Notifications, 2 unread");
  await bell.click();
  const inbox = page.getByRole("dialog", { name: "Notification history" });
  await expect(inbox.getByText("Backup failed")).toBeVisible();
  await expect(inbox.getByText("Nightly scrub")).toBeVisible();
  await expect(inbox.getByText("WT test notification")).toHaveCount(0);
  // They stay marked as new while the list is open.
  await expect(inbox.getByText("New", { exact: true })).toHaveCount(2);
  await inbox.getByRole("button", { name: "Clear notification Backup failed" }).click();
  await expect(inbox.getByText("Backup failed")).toHaveCount(0);
  await inbox.getByRole("button", { name: "Clear all" }).click();
  await answerDialog(page, "Clear all");
  await expect(inbox.getByText("No notifications.")).toBeVisible();
  await page.keyboard.press("Escape");

  // Relay 500 -> shows error alert, keeps subscription.
  await setPushMode("error");
  await section.getByRole("button", { name: "Send test notification" }).click();
  await expect(section.getByRole("alert")).toContainText("No device accepted the test notification.");

  // Relay 500 on a script push -> 202, and the push waits. The next push sends it first.
  await resetPush();
  await setPushMode("error");
  const queueClient = await playwright.request.newContext({
    baseURL: BASE_URL,
    ignoreHTTPSErrors: true,
    storageState: { cookies: [], origins: [] },
  });
  try {
    const send = (title: string) =>
      queueClient.post("/api/push/send", {
        headers: { Authorization: `Bearer ${PUSH_TOKEN}` },
        data: { title, body: "Body" },
      });
    expect((await send("Disk is full")).status()).toBe(202);
    await section.getByRole("button", { name: "Send test notification" }).click();
    await expect(section.getByText("1 waiting")).toBeVisible();
    await setPushMode("good");
    expect((await send("Disk is OK")).status()).toBe(204);
  } finally {
    await queueClient.dispose();
  }
  expect((await pushMessages(CHANNEL)).map((item) => item.title)).toEqual(["Disk is full", "Disk is OK"]);

  // Relay 410 Gone -> prunes stale subscription automatically.
  await setPushMode("gone");
  await section.getByRole("button", { name: "Send test notification" }).click();
  await expect(section.getByText("No devices subscribed.")).toBeVisible();
  await resetPush();
});
