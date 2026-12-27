// Web Push handlers imported by the Workbox service worker (`pwa.config.ts`).

function safePushPath(raw) {
  if (typeof raw !== "string") return "/";
  if (!raw.startsWith("/") || raw.startsWith("//") || raw.includes("\\") || /\s/.test(raw)) return "/";
  return raw;
}

function parsePushPayload(rawText) {
  let title = "Watch Tower";
  let body = "";
  let path = "/";
  let timestamp;
  if (rawText) {
    try {
      const parsed = JSON.parse(rawText);
      if (typeof parsed.title === "string" && parsed.title.length > 0) title = parsed.title;
      if (typeof parsed.body === "string") body = parsed.body;
      path = safePushPath(parsed.path);
      if (Number.isFinite(parsed.timestamp)) timestamp = parsed.timestamp;
    } catch {
      // Keep default fallback fields on malformed payloads.
    }
  }
  return {
    title,
    options: {
      body,
      icon: "/pwa-192.png",
      badge: "/badge-96.png",
      data: { path },
      // The time of the event: WT can send a push later, after a fault.
      ...(timestamp !== undefined && { timestamp }),
    },
  };
}

async function openNotificationTarget(clientsApi, scopeUrl, rawPath) {
  const origin = new URL(scopeUrl).origin;
  const parsed = new URL(safePushPath(rawPath), scopeUrl);
  const target = parsed.origin === origin ? parsed.href : new URL("/", scopeUrl).href;
  const list = await clientsApi.matchAll({ type: "window", includeUncontrolled: true });
  for (const client of list) {
    if (new URL(client.url).origin === origin) {
      if ("navigate" in client && typeof client.navigate === "function") {
        try {
          await client.navigate(target);
        } catch {
          // navigate() fails for a window that this service worker does not control
          // (for example after a hard reload). Open the target in a new window.
          await clientsApi.openWindow(target);
          return;
        }
      }
      await client.focus();
      return;
    }
  }
  await clientsApi.openWindow(target);
}

self.addEventListener("push", (event) => {
  const rawText = event.data ? event.data.text() : null;
  const { title, options } = parsePushPayload(rawText);
  event.waitUntil(self.registration.showNotification(title, options));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const path = event.notification.data ? event.notification.data.path : "/";
  event.waitUntil(openNotificationTarget(self.clients, self.registration.scope, path));
});
