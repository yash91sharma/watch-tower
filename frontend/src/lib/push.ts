// Browser Web Push helpers: support detection, VAPID key decoding, SHA-256 endpoint hashing
// and subscribe / unsubscribe calls.

export type BrowserPushState =
  | { supported: false }
  | { supported: true; permission: NotificationPermission; endpointHash: string | null };

export interface BrowserSubscriptionPayload {
  endpoint: string;
  keys: {
    p256dh: string;
    auth: string;
  };
}

export function isPushSupported(): boolean {
  return (
    typeof window !== "undefined" &&
    "serviceWorker" in navigator &&
    "PushManager" in window &&
    "Notification" in window
  );
}

export function urlBase64ToUint8Array(base64Url: string): Uint8Array<ArrayBuffer> {
  const padding = "=".repeat((4 - (base64Url.length % 4)) % 4);
  const base64 = (base64Url + padding).replace(/-/g, "+").replace(/_/g, "/");
  const raw = atob(base64);
  const output = new Uint8Array(new ArrayBuffer(raw.length));
  for (let index = 0; index < raw.length; index++) {
    output[index] = raw.charCodeAt(index);
  }
  return output;
}

export async function sha256Hex(text: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

export function defaultDeviceLabel(userAgent: string = navigator.userAgent): string {
  if (/pixel/i.test(userAgent)) return "Pixel";
  if (/android/i.test(userAgent)) return "Android";
  if (/iphone|ipad/i.test(userAgent)) return "iOS";
  if (/macintosh|mac os/i.test(userAgent)) return "macOS";
  if (/windows/i.test(userAgent)) return "Windows";
  if (/linux/i.test(userAgent)) return "Linux";
  return "Browser";
}

const SW_TIMEOUT_MS = 1000;
const SW_UNAVAILABLE = Symbol("sw-unavailable");

async function readCurrentSubscription(): Promise<PushSubscription | null | typeof SW_UNAVAILABLE> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const timeout = new Promise<typeof SW_UNAVAILABLE>((resolve) => {
    timer = setTimeout(() => {
      resolve(SW_UNAVAILABLE);
    }, SW_TIMEOUT_MS);
  });
  const lookup = async (): Promise<PushSubscription | null> => {
    const registration = await navigator.serviceWorker.getRegistration();
    return registration ? await registration.pushManager.getSubscription() : null;
  };
  try {
    return await Promise.race([lookup(), timeout]);
  } catch {
    return SW_UNAVAILABLE;
  } finally {
    clearTimeout(timer);
  }
}

export async function readBrowserPushState(): Promise<BrowserPushState> {
  if (!isPushSupported()) return { supported: false };
  const permission = Notification.permission;
  if (permission !== "granted") {
    return {
      supported: true,
      permission,
      endpointHash: null,
    };
  }
  const subscription = await readCurrentSubscription();
  if (subscription === SW_UNAVAILABLE) return { supported: false };
  const endpointHash = subscription ? await sha256Hex(subscription.endpoint) : null;
  return {
    supported: true,
    permission,
    endpointHash,
  };
}

export async function subscribeBrowser(vapidPublicKey: string): Promise<BrowserSubscriptionPayload> {
  const permission =
    Notification.permission === "granted" ? "granted" : await Notification.requestPermission();
  if (permission !== "granted") {
    throw new Error("Notification permission was not granted.");
  }
  const existing = await navigator.serviceWorker.getRegistration();
  const registration = existing ?? (await navigator.serviceWorker.register("/push-sw.js"));
  const subscription =
    (await registration.pushManager.getSubscription()) ??
    (await registration.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: urlBase64ToUint8Array(vapidPublicKey),
    }));
  const json = subscription.toJSON();
  const p256dh = json.keys?.p256dh;
  const auth = json.keys?.auth;
  if (!json.endpoint || !p256dh || !auth) {
    throw new Error("Browser did not return Web Push encryption keys.");
  }
  return {
    endpoint: json.endpoint,
    keys: { p256dh, auth },
  };
}

export async function unsubscribeBrowser(): Promise<void> {
  if (!isPushSupported() || Notification.permission !== "granted") return;
  const subscription = await readCurrentSubscription();
  if (subscription && subscription !== SW_UNAVAILABLE) {
    await subscription.unsubscribe();
  }
}
