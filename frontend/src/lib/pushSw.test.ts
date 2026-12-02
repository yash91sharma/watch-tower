import { expect, test, vi } from "vitest";

import { openNotificationTarget, parsePushPayload, safePushPath } from "@/lib/pushSw";

test("safePushPath allows only relative WT paths", () => {
  expect(safePushPath("/containers/web")).toBe("/containers/web");
  expect(safePushPath("/apps?group=demo")).toBe("/apps?group=demo");
  expect(safePushPath("https://evil.example")).toBe("/");
  expect(safePushPath("//evil.example")).toBe("/");
  expect(safePushPath("/bad path")).toBe("/");
  expect(safePushPath(null)).toBe("/");
  expect(safePushPath(123)).toBe("/");
});

test("parsePushPayload formats valid JSON and falls back on bad input", () => {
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
});
