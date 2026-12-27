import { readFileSync } from "node:fs";
import { join } from "node:path";
import vm from "node:vm";

import { expect, test, vi } from "vitest";

interface PushSwContext {
  safePushPath: (raw: unknown) => string;
  parsePushPayload: (rawText: string | null) => {
    title: string;
    options: { body: string; icon: string; badge: string; data: { path: string } };
  };
  openNotificationTarget: (
    clientsApi: {
      matchAll: (options: { type: "window"; includeUncontrolled: boolean }) => Promise<unknown[]>;
      openWindow: (url: string) => Promise<unknown>;
    },
    scopeUrl: string,
    rawPath: unknown,
  ) => Promise<void>;
  listeners: Map<string, (event: unknown) => void>;
  showNotification: ReturnType<typeof vi.fn>;
  matchAll: ReturnType<typeof vi.fn>;
  openWindow: ReturnType<typeof vi.fn>;
}

function loadPushSw(): PushSwContext {
  const source = readFileSync(join(process.cwd(), "public", "push-sw.js"), "utf8");
  const listeners = new Map<string, (event: unknown) => void>();
  const showNotification = vi.fn().mockResolvedValue(undefined);
  const matchAll = vi.fn().mockResolvedValue([]);
  const openWindow = vi.fn().mockResolvedValue(undefined);
  const selfStub = {
    addEventListener: (name: string, fn: (event: unknown) => void) => {
      listeners.set(name, fn);
    },
    registration: {
      scope: "https://wt.test/",
      showNotification,
    },
    clients: { matchAll, openWindow },
  };
  const sandbox = { self: selfStub, URL };
  vm.runInNewContext(source, sandbox, { filename: "public/push-sw.js" });
  const exports = sandbox as unknown as Pick<
    PushSwContext,
    "safePushPath" | "parsePushPayload" | "openNotificationTarget"
  >;
  return {
    ...exports,
    listeners,
    showNotification,
    matchAll,
    openWindow,
  };
}

test("safePushPath allows only relative WT paths", () => {
  const { safePushPath } = loadPushSw();

  expect(safePushPath("/containers/web")).toBe("/containers/web");
  expect(safePushPath("/apps?group=demo")).toBe("/apps?group=demo");
  expect(safePushPath("https://evil.example")).toBe("/");
  expect(safePushPath("//evil.example")).toBe("/");
  expect(safePushPath("/\\evil.example")).toBe("/");
  expect(safePushPath("/foo\\bar")).toBe("/");
  expect(safePushPath("/bad path")).toBe("/");
  expect(safePushPath(null)).toBe("/");
  expect(safePushPath(123)).toBe("/");
});

test("parsePushPayload formats valid JSON and falls back on bad input", () => {
  const { parsePushPayload } = loadPushSw();

  expect(
    parsePushPayload(
      JSON.stringify({ title: "web is unhealthy", body: "Health check failed", path: "/containers/web" }),
    ),
  ).toEqual({
    title: "web is unhealthy",
    options: {
      body: "Health check failed",
      icon: "/pwa-192.png",
      badge: "/badge-96.png",
      data: { path: "/containers/web" },
    },
  });

  expect(parsePushPayload(JSON.stringify({ title: "", body: 42, path: "//evil" }))).toEqual({
    title: "Watch Tower",
    options: {
      body: "",
      icon: "/pwa-192.png",
      badge: "/badge-96.png",
      data: { path: "/" },
    },
  });

  expect(
    parsePushPayload(JSON.stringify({ title: "web crashed", body: "Exit code 1.", path: "/", timestamp: 1767225600000 })).options,
  ).toHaveProperty("timestamp", 1767225600000);
  expect(parsePushPayload(JSON.stringify({ title: "a", timestamp: "soon" })).options).not.toHaveProperty("timestamp");

  expect(parsePushPayload("not-json")).toEqual({
    title: "Watch Tower",
    options: {
      body: "",
      icon: "/pwa-192.png",
      badge: "/badge-96.png",
      data: { path: "/" },
    },
  });

  expect(parsePushPayload(null)).toEqual({
    title: "Watch Tower",
    options: {
      body: "",
      icon: "/pwa-192.png",
      badge: "/badge-96.png",
      data: { path: "/" },
    },
  });
});

test("openNotificationTarget navigates and focuses an open same-origin client", async () => {
  const { openNotificationTarget } = loadPushSw();
  const navigate = vi.fn().mockResolvedValue(undefined);
  const focus = vi.fn().mockResolvedValue(undefined);
  const openWindow = vi.fn().mockResolvedValue(undefined);
  const clientsApi = {
    matchAll: vi.fn().mockResolvedValue([
      { url: "https://other.example/", focus: vi.fn() },
      { url: "https://wt.test/apps", navigate, focus },
    ]),
    openWindow,
  };

  await openNotificationTarget(clientsApi, "https://wt.test/", "/containers/web");

  expect(navigate).toHaveBeenCalledWith("https://wt.test/containers/web");
  expect(focus).toHaveBeenCalled();
  expect(openWindow).not.toHaveBeenCalled();
});

test("openNotificationTarget focuses client without navigate method or opens a new window", async () => {
  const { openNotificationTarget } = loadPushSw();
  const focus = vi.fn().mockResolvedValue(undefined);
  const openWindow = vi.fn().mockResolvedValue(undefined);

  await openNotificationTarget(
    {
      matchAll: vi.fn().mockResolvedValue([{ url: "https://wt.test/", focus }]),
      openWindow,
    },
    "https://wt.test/",
    "/settings",
  );
  expect(focus).toHaveBeenCalled();

  await openNotificationTarget(
    {
      matchAll: vi.fn().mockResolvedValue([]),
      openWindow,
    },
    "https://wt.test/",
    "https://evil.example",
  );
  expect(openWindow).toHaveBeenCalledWith("https://wt.test/");

  await openNotificationTarget(
    {
      matchAll: vi.fn().mockResolvedValue([]),
      openWindow,
    },
    "https://wt.test/",
    "/\\evil.example",
  );
  expect(openWindow).toHaveBeenLastCalledWith("https://wt.test/");
});

test("push and notificationclick listeners wire to registration and clients", async () => {
  const sw = loadPushSw();
  const pending: Promise<unknown>[] = [];
  const waitUntil = (promise: Promise<unknown>) => {
    pending.push(promise);
  };

  sw.listeners.get("push")?.({
    data: { text: () => JSON.stringify({ title: "Alert", body: "Disk full", path: "/apps" }) },
    waitUntil,
  });
  sw.listeners.get("push")?.({ data: null, waitUntil });

  const close = vi.fn();
  sw.listeners.get("notificationclick")?.({
    notification: { close, data: { path: "/apps" } },
    waitUntil,
  });
  sw.listeners.get("notificationclick")?.({
    notification: { close, data: null },
    waitUntil,
  });
  await Promise.all(pending);

  expect(sw.showNotification).toHaveBeenCalledWith("Alert", {
    body: "Disk full",
    icon: "/pwa-192.png",
    badge: "/badge-96.png",
    data: { path: "/apps" },
  });
  expect(sw.showNotification).toHaveBeenCalledWith("Watch Tower", {
    body: "",
    icon: "/pwa-192.png",
    badge: "/badge-96.png",
    data: { path: "/" },
  });
  expect(close).toHaveBeenCalledTimes(2);
  expect(sw.openWindow).toHaveBeenCalledWith("https://wt.test/apps");
  expect(sw.openWindow).toHaveBeenCalledWith("https://wt.test/");
});

test("openNotificationTarget opens a new window when the open client cannot navigate", async () => {
  // navigate() rejects for a window that this service worker does not control.
  const { openNotificationTarget } = loadPushSw();
  const navigate = vi.fn().mockRejectedValue(new TypeError("not controlled"));
  const focus = vi.fn().mockResolvedValue(undefined);
  const openWindow = vi.fn().mockResolvedValue(undefined);

  await openNotificationTarget(
    { matchAll: vi.fn().mockResolvedValue([{ url: "https://wt.test/apps", navigate, focus }]), openWindow },
    "https://wt.test/",
    "/containers/web",
  );

  expect(openWindow).toHaveBeenCalledWith("https://wt.test/containers/web");
  expect(focus).not.toHaveBeenCalled();
});
