import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { sha256Hex } from "@/lib/push";
import { answerDialog } from "@/test/confirm";
import { stubBrowserPush } from "@/test/push";
import { renderRoute } from "@/test/render";
import { server } from "@/test/server";
import { openSettingsSections } from "@/test/settings";

// The Settings page opens its sections only on a click: open all of them first.
beforeEach(() => {
  openSettingsSections();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function mockBrowserPush(options: {
  supported?: boolean;
  permission?: NotificationPermission;
  requestResult?: NotificationPermission;
  endpoint?: string | null;
}) {
  return stubBrowserPush({
    supported: options.supported,
    permission: options.permission,
    requestResult: options.requestResult,
    existingSub: options.endpoint ? { endpoint: options.endpoint, p256dh: "pub-key", auth: "auth-key" } : null,
    newSub: { endpoint: "https://fcm.googleapis.com/fcm/send/pixel", p256dh: "pub-key", auth: "auth-key" },
  });
}

test("unsupported browser shows help text and existing devices", async () => {
  mockBrowserPush({ supported: false });
  server.use(
    http.get("*/api/push", () =>
      HttpResponse.json({
        vapid_public_key: "SGVsbG8tX34",
        subscriptions: [
          {
            id: 1,
            endpoint_hash: "other-hash",
            label: "Pixel 10 Pro",
            created: "2026-12-01T10:00:00Z",
          },
        ],
      }),
    ),
  );
  renderRoute("/settings");

  const section = within(await screen.findByRole("region", { name: "Notifications" }));
  expect(await section.findByText(/does not support Web Push/)).toBeInTheDocument();
  expect(section.getByText("Pixel 10 Pro")).toBeInTheDocument();
  expect(section.queryByText("This device")).not.toBeInTheDocument();
});

test("blocked notification permission shows guidance", async () => {
  mockBrowserPush({ permission: "denied" });
  renderRoute("/settings");

  const section = within(await screen.findByRole("region", { name: "Notifications" }));
  expect(await section.findByText(/Notifications are blocked/)).toBeInTheDocument();
  expect(section.getByText("No devices subscribed.")).toBeInTheDocument();
});

test("enable, send test, and remove this device work end to end", async () => {
  const { unsubscribe } = mockBrowserPush({ permission: "default" });
  const pixelHash = await sha256Hex("https://fcm.googleapis.com/fcm/send/pixel");
  let subscriptions: { id: number; endpoint_hash: string; label: string; created: string }[] = [];
  let postedBody: unknown;

  server.use(
    http.get("*/api/push", () =>
      HttpResponse.json({ vapid_public_key: "SGVsbG8tX34", subscriptions }),
    ),
    http.post("*/api/push/subscriptions", async ({ request }) => {
      postedBody = await request.json();
      const item = {
        id: 7,
        endpoint_hash: pixelHash,
        label: "Pixel 10 Pro",
        created: "2026-12-02T12:00:00Z",
      };
      subscriptions = [item];
      return HttpResponse.json(item, { status: 201 });
    }),
    http.post("*/api/push/test", () => new HttpResponse(null, { status: 204 })),
    http.delete("*/api/push/subscriptions/:id", () => {
      subscriptions = [];
      return new HttpResponse(null, { status: 204 });
    }),
  );

  const user = userEvent.setup();
  renderRoute("/settings");

  const section = within(await screen.findByRole("region", { name: "Notifications" }));
  const input = await section.findByLabelText("Device name");
  await user.clear(input);
  await user.type(input, "Pixel 10 Pro");
  await user.click(section.getByRole("button", { name: "Enable on this device" }));

  expect(await section.findByText("This device")).toBeInTheDocument();
  expect(postedBody).toEqual({
    endpoint: "https://fcm.googleapis.com/fcm/send/pixel",
    keys: { p256dh: "pub-key", auth: "auth-key" },
    label: "Pixel 10 Pro",
  });

  await user.click(section.getByRole("button", { name: "Send test notification" }));
  expect(await section.findByText("Test notification sent.")).toBeInTheDocument();

  await user.click(section.getByRole("button", { name: "Remove Pixel 10 Pro" }));
  await answerDialog(user, "Remove Pixel 10 Pro?", "Remove");
  expect(await section.findByText("No devices subscribed.")).toBeInTheDocument();
  expect(unsubscribe).toHaveBeenCalledOnce();
});

test("removing a different device does not unsubscribe this browser, and test errors show", async () => {
  const { unsubscribe } = mockBrowserPush({
    permission: "granted",
    endpoint: "https://fcm.googleapis.com/fcm/send/mine",
  });
  const myHash = await sha256Hex("https://fcm.googleapis.com/fcm/send/mine");
  let subscriptions = [
    { id: 1, endpoint_hash: myHash, label: "Pixel", created: "2026-12-02T12:00:00Z" },
    { id: 2, endpoint_hash: "other", label: "Laptop", created: "2026-12-02T12:00:00Z" },
  ];

  server.use(
    http.get("*/api/push", () =>
      HttpResponse.json({ vapid_public_key: "SGVsbG8tX34", subscriptions }),
    ),
    http.delete("*/api/push/subscriptions/2", () => {
      subscriptions = subscriptions.filter((item) => item.id !== 2);
      return new HttpResponse(null, { status: 204 });
    }),
    http.post("*/api/push/test", () =>
      HttpResponse.json({ error: "Bad Gateway", detail: "No device accepted the test notification." }, { status: 502 }),
    ),
  );

  const user = userEvent.setup();
  renderRoute("/settings");

  const section = within(await screen.findByRole("region", { name: "Notifications" }));
  await user.click(await section.findByRole("button", { name: "Remove Laptop" }));
  await answerDialog(user, "Remove Laptop?", "Remove");
  expect(unsubscribe).not.toHaveBeenCalled();

  await user.click(section.getByRole("button", { name: "Send test notification" }));
  expect(await section.findByRole("alert")).toHaveTextContent("No device accepted the test notification.");
});

test("a device shows its delivery status", async () => {
  mockBrowserPush({ supported: false });
  const device = { endpoint_hash: "hash", created: "2026-12-01T10:00:00Z" };
  server.use(
    http.get("*/api/push", () =>
      HttpResponse.json({
        vapid_public_key: "SGVsbG8tX34",
        subscriptions: [
          { ...device, id: 1, label: "Pixel", delivery_status: "2 waiting" },
          { ...device, id: 2, label: "Laptop", delivery_status: null },
        ],
      }),
    ),
  );
  renderRoute("/settings");

  const section = within(await screen.findByRole("region", { name: "Notifications" }));
  const rows = (await section.findAllByRole("listitem")).map((row) => row.textContent);
  expect(rows).toEqual([expect.stringMatching(/^Pixel2 waiting/), expect.stringMatching(/^LaptopAdded/)]);
});

test("push load error shows inside the Notifications section", async () => {
  server.use(
    http.get("*/api/push", () =>
      HttpResponse.json({ error: "Internal Server Error", detail: "Cannot read the VAPID key." }, { status: 500 }),
    ),
  );
  renderRoute("/settings");

  const section = within(await screen.findByRole("region", { name: "Notifications" }));
  expect(await section.findByRole("alert")).toHaveTextContent("Cannot read the VAPID key.");
});
