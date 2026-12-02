// Pure Service Worker Web Push helpers (tested in Vitest; mirrored in public/push-sw.js).

export interface PushNotificationSpec {
  title: string;
  options: {
    body: string;
    icon: string;
    badge: string;
    data: { path: string };
  };
}

export interface WindowClientLike {
  url: string;
  focus: () => Promise<unknown>;
  navigate?: (url: string) => Promise<unknown>;
}

export interface ClientsLike {
  matchAll: (options: { type: "window"; includeUncontrolled: boolean }) => Promise<readonly WindowClientLike[]>;
  openWindow: (url: string) => Promise<unknown>;
}

export function safePushPath(raw: unknown): string {
  if (typeof raw !== "string") return "/";
  if (!raw.startsWith("/") || raw.startsWith("//") || /\s/.test(raw)) return "/";
  return raw;
}

export function parsePushPayload(rawText: string | null): PushNotificationSpec {
  let title = "Watch Tower";
  let body = "";
  let path = "/";
  if (rawText) {
    try {
      const parsed = JSON.parse(rawText) as { title?: unknown; body?: unknown; path?: unknown };
      if (typeof parsed.title === "string" && parsed.title.length > 0) title = parsed.title;
      if (typeof parsed.body === "string") body = parsed.body;
      path = safePushPath(parsed.path);
    } catch {
      // Keep fallback fields on malformed JSON.
    }
  }
  return {
    title,
    options: {
      body,
      icon: "/pwa-192.png",
      badge: "/badge-96.png",
      data: { path },
    },
  };
}

export async function openNotificationTarget(
  clientsApi: ClientsLike,
  scopeUrl: string,
  rawPath: unknown,
): Promise<void> {
  const target = new URL(safePushPath(rawPath), scopeUrl).href;
  const origin = new URL(scopeUrl).origin;
  const list = await clientsApi.matchAll({ type: "window", includeUncontrolled: true });
  for (const client of list) {
    if (new URL(client.url).origin === origin) {
      if (client.navigate) {
        await client.navigate(target);
      }
      await client.focus();
      return;
    }
  }
  await clientsApi.openWindow(target);
}
