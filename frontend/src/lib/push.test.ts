import { afterEach, expect, test, vi } from "vitest";

import {
  defaultDeviceLabel,
  isPushSupported,
  readBrowserPushState,
  sha256Hex,
  subscribeBrowser,
  unsubscribeBrowser,
  urlBase64ToUint8Array,
} from "@/lib/push";

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

test("urlBase64ToUint8Array decodes unpadded base64url bytes", () => {
  // "Hello-_~" -> SGVsbG8tX34
  const bytes = urlBase64ToUint8Array("SGVsbG8tX34");
  expect(new TextDecoder().decode(bytes)).toBe("Hello-_~");
});

test("sha256Hex matches standard lowercase SHA-256 hex", async () => {
  expect(await sha256Hex("abc")).toBe(
    "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
  );
});

test("defaultDeviceLabel detects common platforms", () => {
  expect(defaultDeviceLabel("Mozilla/5.0 (Linux; Android 16; Pixel 10 Pro)")).toBe("Pixel");
  expect(defaultDeviceLabel("Mozilla/5.0 (Linux; Android 16; SM-S938B)")).toBe("Android");
  expect(defaultDeviceLabel("Mozilla/5.0 (iPhone; CPU iPhone OS 19_0 like Mac OS X)")).toBe("iOS");
  expect(defaultDeviceLabel("Mozilla/5.0 (Macintosh; Intel Mac OS X 15_0)")).toBe("macOS");
  expect(defaultDeviceLabel("Mozilla/5.0 (Windows NT 10.0; Win64; x64)")).toBe("Windows");
  expect(defaultDeviceLabel("Mozilla/5.0 (X11; Linux x86_64)")).toBe("Linux");
  expect(defaultDeviceLabel("CustomAgent/1.0")).toBe("Browser");
});

test("unsupported browser reports supported: false", async () => {
  expect(isPushSupported()).toBe(false);
  expect(await readBrowserPushState()).toEqual({ supported: false });
  await unsubscribeBrowser();
});

function stubPushGlobals(options: {
  permission?: NotificationPermission;
  requestResult?: NotificationPermission;
  existingSub?: { endpoint: string; p256dh?: string; auth?: string } | null;
  newSub?: { endpoint: string; p256dh?: string; auth?: string };
  hasExistingReg?: boolean;
}) {
  const unsubscribe = vi.fn().mockResolvedValue(true);
  const makeSub = (data: { endpoint: string; p256dh?: string; auth?: string }) => ({
    endpoint: data.endpoint,
    unsubscribe,
    toJSON: () => ({
      endpoint: data.endpoint,
      keys: data.p256dh && data.auth ? { p256dh: data.p256dh, auth: data.auth } : undefined,
    }),
  });
  let currentSub = options.existingSub ? makeSub(options.existingSub) : null;
  const subscribe = vi.fn().mockImplementation(() => {
    const created = makeSub(options.newSub ?? { endpoint: "https://fcm.googleapis.com/fcm/send/new", p256dh: "pub", auth: "sec" });
    currentSub = created;
    return Promise.resolve(created);
  });
  const reg = {
    pushManager: {
      getSubscription: vi.fn().mockImplementation(() => Promise.resolve(currentSub)),
      subscribe,
    },
  };
  let registered = options.hasExistingReg !== false;
  const register = vi.fn().mockImplementation(() => {
    registered = true;
    return Promise.resolve(reg);
  });
  let currentPermission: NotificationPermission = options.permission ?? "default";
  const getRegistration = vi.fn().mockImplementation(() => Promise.resolve(registered ? reg : undefined));
  vi.stubGlobal("PushManager", {});
  vi.stubGlobal("Notification", {
    get permission() {
      return currentPermission;
    },
    requestPermission: vi.fn().mockImplementation(() => {
      currentPermission = options.requestResult ?? "granted";
      return Promise.resolve(currentPermission);
    }),
  });
  Object.defineProperty(navigator, "serviceWorker", {
    configurable: true,
    value: {
      getRegistration,
      register,
      ready: Promise.resolve(reg),
    },
  });
  return { subscribe, unsubscribe, register, getRegistration };
}

test("readBrowserPushState, subscribeBrowser and unsubscribeBrowser work end to end", async () => {
  const { subscribe, unsubscribe, register, getRegistration } = stubPushGlobals({
    permission: "default",
    requestResult: "granted",
    existingSub: null,
    hasExistingReg: false,
  });

  expect(isPushSupported()).toBe(true);
  await unsubscribeBrowser();
  expect(await readBrowserPushState()).toEqual({
    supported: true,
    permission: "default",
    endpointHash: null,
  });
  expect(getRegistration).not.toHaveBeenCalled();

  const payload = await subscribeBrowser("SGVsbG8tX34");
  expect(register).toHaveBeenCalledWith("/push-sw.js");
  expect(subscribe).toHaveBeenCalledOnce();
  expect(payload).toEqual({
    endpoint: "https://fcm.googleapis.com/fcm/send/new",
    keys: { p256dh: "pub", auth: "sec" },
  });

  const stateAfter = await readBrowserPushState();
  expect(stateAfter).toEqual({
    supported: true,
    permission: "granted",
    endpointHash: await sha256Hex("https://fcm.googleapis.com/fcm/send/new"),
  });

  await unsubscribeBrowser();
  expect(unsubscribe).toHaveBeenCalledOnce();
});

test("subscribeBrowser reuses existing subscription and rejects denied or missing keys", async () => {
  stubPushGlobals({
    permission: "granted",
    existingSub: { endpoint: "https://fcm.googleapis.com/fcm/send/existing", p256dh: "p1", auth: "a1" },
  });
  expect(await subscribeBrowser("SGVsbG8tX34")).toEqual({
    endpoint: "https://fcm.googleapis.com/fcm/send/existing",
    keys: { p256dh: "p1", auth: "a1" },
  });

  stubPushGlobals({ permission: "default", requestResult: "denied" });
  await expect(subscribeBrowser("SGVsbG8tX34")).rejects.toThrow("Notification permission was not granted.");

  stubPushGlobals({
    permission: "granted",
    existingSub: null,
    hasExistingReg: false,
    newSub: { endpoint: "https://fcm.googleapis.com/fcm/send/no-keys" },
  });
  expect(await readBrowserPushState()).toEqual({
    supported: true,
    permission: "granted",
    endpointHash: null,
  });
  await unsubscribeBrowser();
  await expect(subscribeBrowser("SGVsbG8tX34")).rejects.toThrow("Browser did not return Web Push encryption keys.");
});

test("readBrowserPushState reports supported: false when serviceWorker or pushManager rejects or hangs", async () => {
  vi.stubGlobal("PushManager", {});
  vi.stubGlobal("Notification", { permission: "granted", requestPermission: vi.fn() });
  Object.defineProperty(navigator, "serviceWorker", {
    configurable: true,
    value: {
      getRegistration: vi.fn().mockRejectedValue(new DOMException("Blocked", "SecurityError")),
    },
  });
  expect(await readBrowserPushState()).toEqual({ supported: false });

  vi.useFakeTimers();
  Object.defineProperty(navigator, "serviceWorker", {
    configurable: true,
    value: {
      getRegistration: vi.fn().mockResolvedValue({
        pushManager: {
          getSubscription: vi.fn().mockImplementation(() => new Promise<PushSubscription | null>(() => undefined)),
        },
      }),
    },
  });
  const pending = readBrowserPushState();
  await vi.advanceTimersByTimeAsync(1000);
  expect(await pending).toEqual({ supported: false });
});
