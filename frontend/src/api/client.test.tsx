import { screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { expect, test, vi } from "vitest";

import { api, ApiError, shouldRetry, unwrap } from "@/api/client";
import { getTabToken, setTabToken } from "@/lib/sessionLock";
import { renderRoute } from "@/test/render";
import { server } from "@/test/server";

const unauthorized = () => HttpResponse.json({ error: "Unauthorized", detail: "Log in first" }, { status: 401 });

test("a 401 opens /login", async () => {
  server.use(http.get("*/api/containers", unauthorized));
  const { router } = renderRoute("/settings");
  await screen.findByRole("heading", { level: 1, name: "Settings" });
  // The session expired: the auth guard must get the new state, not use the old one.
  server.use(http.get("*/api/auth/state", () => HttpResponse.json({ setup_required: false, logged_in: false })));
  const paths: string[] = [];
  router.subscribe((state) => paths.push(state.location.pathname));

  await api.GET("/api/containers");

  expect(await screen.findByRole("heading", { level: 1, name: "Log in" })).toBeInTheDocument();
  expect(paths).not.toContain("/");
  expect(router.state.location.pathname).toBe("/login");
});

test("a 401 from an auth route does not open /login", async () => {
  server.use(http.post("*/api/auth/login", unauthorized));
  const { router } = renderRoute("/settings");

  await api.POST("/api/auth/login", { body: { password: "x", totp_code: "1" } });

  expect(router.state.location.pathname).toBe("/settings");
});

test("a 401 from /api/auth/keepalive clears RAM token and opens /login", async () => {
  setTabToken("active-token");
  server.use(http.post("*/api/auth/keepalive", unauthorized));
  const { router } = renderRoute("/settings");
  await screen.findByRole("heading", { level: 1, name: "Settings" });
  server.use(http.get("*/api/auth/state", () => HttpResponse.json({ setup_required: false, logged_in: false })));

  await api.POST("/api/auth/keepalive");

  expect(await screen.findByRole("heading", { level: 1, name: "Log in" })).toBeInTheDocument();
  expect(getTabToken()).toBeNull();
  expect(router.state.location.pathname).toBe("/login");
});

test("the client sends same-origin cookies and the RAM Bearer token", async () => {
  setTabToken("tab-secret");
  let credentials: RequestCredentials | undefined;
  let authHeader: string | null = null;
  server.use(
    http.get("*/api/health", ({ request }) => {
      credentials = request.credentials;
      authHeader = request.headers.get("authorization");
      return HttpResponse.json({ status: "ok" });
    }),
  );

  await api.GET("/api/health");

  expect(credentials).toBe("same-origin");
  expect(authHeader).toBe("Bearer tab-secret");
});

test("unwrap gives the data", async () => {
  server.use(http.get("*/api/health", () => HttpResponse.json({ status: "ok" })));

  expect(unwrap(await api.GET("/api/health"))).toEqual({ status: "ok" });
});

test("unwrap throws an ApiError with the status and the detail", async () => {
  server.use(
    http.get("*/api/settings", () =>
      HttpResponse.json({ error: "Not Found", detail: "No such thing" }, { status: 404 }),
    ),
  );

  const error = await api.GET("/api/settings").then(unwrap).catch((caught: unknown) => caught);

  expect(error).toBeInstanceOf(ApiError);
  expect(error).toMatchObject({ status: 404, message: "No such thing", fields: [] });
});

test("unwrap gives the Retry-After seconds", async () => {
  server.use(
    http.post("*/api/auth/login", () =>
      HttpResponse.json(
        { error: "Too Many Requests", detail: "Too many failed attempts. Try again later." },
        { status: 429, headers: { "Retry-After": "120" } },
      ),
    ),
  );

  const error = await api
    .POST("/api/auth/login", { body: { password: "x", totp_code: "1" } })
    .then(unwrap)
    .catch((caught: unknown) => caught);

  expect(error).toMatchObject({ status: 429, retryAfter: 120, reauthRequired: false });
});

test("unwrap marks 403 with X-WT-Reauth-Required as reauthRequired", async () => {
  server.use(
    http.post("*/api/mcp-tokens", () =>
      HttpResponse.json(
        { error: "Forbidden", detail: "Confirm your identity to continue." },
        { status: 403, headers: { "X-WT-Reauth-Required": "true" } },
      ),
    ),
  );

  const error = await api
    .POST("/api/mcp-tokens", { body: { label: "Agent", allow_logs: false } })
    .then(unwrap)
    .catch((caught: unknown) => caught);

  expect(error).toMatchObject({
    status: 403,
    message: "Confirm your identity to continue.",
    reauthRequired: true,
  });
});

test("unwrap gives the field errors of a 422", async () => {
  const fields = [{ field: "password", message: "String should have at least 12 characters" }];
  server.use(
    http.get("*/api/settings", () =>
      HttpResponse.json({ error: "Unprocessable Content", detail: fields }, { status: 422 }),
    ),
  );

  const error = await api.GET("/api/settings").then(unwrap).catch((caught: unknown) => caught);

  expect(error).toMatchObject({ status: 422, message: "Unprocessable Content", fields });
});

test("unwrap of an error with no WT body gives the status text", async () => {
  server.use(http.get("*/api/settings", () => new HttpResponse("Bad Gateway", { status: 502, statusText: "Bad Gateway" })));

  const error = await api.GET("/api/settings").then(unwrap).catch((caught: unknown) => caught);

  expect(error).toBeInstanceOf(ApiError);
  expect(error).toMatchObject({ status: 502, message: "Bad Gateway", fields: [], retryAfter: null });
});

test("unwrap of a 422 with no error name gives the status text", async () => {
  const fields = [{ field: "tail", message: "Input should be a valid integer" }];
  server.use(
    http.get("*/api/settings", () =>
      HttpResponse.json({ detail: fields }, { status: 422, statusText: "Unprocessable Content" }),
    ),
  );

  const error = await api.GET("/api/settings").then(unwrap).catch((caught: unknown) => caught);

  expect(error).toMatchObject({ status: 422, message: "Unprocessable Content", fields });
});

test("before the app sets a 401 handler, a 401 does nothing", async () => {
  vi.resetModules();
  const fresh = await import("@/api/client");
  server.use(http.get("*/api/containers", unauthorized));

  const result = await fresh.api.GET("/api/containers");

  expect(result.response.status).toBe(401);
});

test("a query tries again after a network or server error, not after a 4xx", () => {
  expect(shouldRetry(0, new ApiError(404, "No container 'web'"))).toBe(false);
  expect(shouldRetry(0, new ApiError(422, "Unprocessable Content"))).toBe(false);
  expect(shouldRetry(0, new ApiError(502, "Bad Gateway"))).toBe(true);
  expect(shouldRetry(0, new TypeError("Failed to fetch"))).toBe(true);
  // At most 3 tries again, as the TanStack Query default.
  expect(shouldRetry(2, new ApiError(500, "Error"))).toBe(true);
  expect(shouldRetry(3, new ApiError(500, "Error"))).toBe(false);
});

test("unwrap of an error with no WT body and no status text (HTTP/2) gives the status", () => {
  // msw always sets a status text. A plain Response has none, as over HTTP/2.
  const response = new Response("Bad Gateway", { status: 502 });

  expect(() => unwrap({ error: "Bad Gateway", response })).toThrow(expect.objectContaining({ status: 502, message: "HTTP 502" }));
});
