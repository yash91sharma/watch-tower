// Shared MSW handlers: default API answers for all tests.
// A test changes an answer for itself with server.use(...).
import { http, HttpResponse, type HttpHandler } from "msw";

import type { History } from "@/api/types";

import {
  containerDetail,
  history,
  mcpTokensOut,
  notificationsOut,
  overview,
  passkeyStateOut,
  pushStateOut,
  settingsOut,
  sparklines,
} from "@/test/fixtures";
import { FakeSse } from "@/test/sse";

export const handlers: HttpHandler[] = [
  // The admin is logged in, so the auth guard opens the app.
  http.get("*/api/auth/state", () =>
    HttpResponse.json({
      setup_required: false,
      logged_in: true,
      has_passkeys: false,
      idle_timeout_seconds: 300,
      expires_at: "2026-01-01T00:05:00Z",
    }),
  ),
  http.post("*/api/auth/keepalive", () =>
    HttpResponse.json({ expires_at: "2026-01-01T00:05:00Z", idle_timeout_seconds: 300 }),
  ),
  http.post("*/api/auth/logout", () => new HttpResponse(null, { status: 204 })),
  http.get("*/api/stream", ({ request }) => FakeSse.handle(request)),
  http.get("*/api/containers/:name/logs", ({ request }) => FakeSse.handle(request)),
  http.get("*/api/containers", () => HttpResponse.json([])),
  http.get("*/api/containers/:name", ({ params }) => HttpResponse.json(containerDetail({ name: String(params.name) }))),
  http.get("*/api/settings", () => HttpResponse.json(settingsOut())),
  http.get("*/api/passkeys", () => HttpResponse.json(passkeyStateOut())),
  http.get("*/api/mcp-tokens", () => HttpResponse.json(mcpTokensOut())),
  http.get("*/api/push", () => HttpResponse.json(pushStateOut())),
  http.get("*/api/notifications", () => HttpResponse.json(notificationsOut())),
  http.post("*/api/notifications/read", () => new HttpResponse(null, { status: 204 })),
  http.delete("*/api/notifications/:id", () => new HttpResponse(null, { status: 204 })),
  http.delete("*/api/notifications", () => new HttpResponse(null, { status: 204 })),
  http.get("*/api/metrics/overview", () => HttpResponse.json(overview())),
  http.get("*/api/metrics/sparklines", () => HttpResponse.json(sparklines())),
  http.get("*/api/metrics/vm/history", ({ request }) =>
    HttpResponse.json(history({ range: new URL(request.url).searchParams.get("range") as History["range"] })),
  ),
  http.get("*/api/metrics/containers/:name/history", ({ request }) =>
    HttpResponse.json(history({ range: new URL(request.url).searchParams.get("range") as History["range"] })),
  ),
  // No traffic and no error lines: the container page has no Traffic charts.
  http.get("*/api/metrics/containers/:name/traffic", () => HttpResponse.json(history({ charts: [] }))),
  http.get("*/api/metrics/containers/:name/errors", () => HttpResponse.json({ history: history({ charts: [] }), top: [] })),
  http.get("*/api/checks/status", () => HttpResponse.json({ running: false, last_run: null, counts: {} })),
];
