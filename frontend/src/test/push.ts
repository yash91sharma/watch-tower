// Shared browser Web Push API stubs for Vitest tests.
import { vi } from "vitest";

interface FakeSubSpec {
  endpoint: string;
  p256dh?: string;
  auth?: string;
}

export function stubBrowserPush(options: {
  supported?: boolean;
  permission?: NotificationPermission;
  requestResult?: NotificationPermission;
  existingSub?: FakeSubSpec | null;
  newSub?: FakeSubSpec;
  hasExistingReg?: boolean;
} = {}) {
  const unsubscribe = vi.fn<() => Promise<boolean>>().mockResolvedValue(true);
  if (options.supported === false) {
    return {
      subscribe: vi.fn(),
      unsubscribe,
      register: vi.fn(),
      getRegistration: vi.fn(),
    };
  }
  let currentSub: ReturnType<typeof makeSub> | null = null;
  const makeSub = (data: FakeSubSpec) => ({
    endpoint: data.endpoint,
    unsubscribe: () => {
      currentSub = null;
      return unsubscribe();
    },
    toJSON: () => ({
      endpoint: data.endpoint,
      keys: data.p256dh && data.auth ? { p256dh: data.p256dh, auth: data.auth } : undefined,
    }),
  });
  currentSub = options.existingSub ? makeSub(options.existingSub) : null;

  const subscribe = vi.fn().mockImplementation(() => {
    const created = makeSub(
      options.newSub ?? {
        endpoint: "https://fcm.googleapis.com/fcm/send/new",
        p256dh: "pub",
        auth: "sec",
      },
    );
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
