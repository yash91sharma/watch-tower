import { act, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { expect, test, vi } from "vitest";

import { authStateQuery } from "@/api/queries";
import { getTabToken } from "@/lib/sessionLock";
import { renderRoute } from "@/test/render";
import { server } from "@/test/server";

const states = {
  "setup required": { setup_required: true, logged_in: false },
  "logged out": { setup_required: false, logged_in: false },
  "logged in": { setup_required: false, logged_in: true },
};

test.each([
  ["setup required", "/", "/setup", "Set up Watch Tower"],
  ["setup required", "/login", "/setup", "Set up Watch Tower"],
  ["setup required", "/setup", "/setup", "Set up Watch Tower"],
  ["logged out", "/settings", "/login", "Log in"],
  ["logged out", "/setup", "/login", "Log in"],
  ["logged out", "/login", "/login", "Log in"],
  ["logged in", "/login", "/", "Overview"],
  ["logged in", "/setup", "/", "Overview"],
  ["logged in", "/settings", "/settings", "Settings"],
] as const)("%s: %s opens %s", async (state, from, to, heading) => {
  server.use(http.get("*/api/auth/state", () => HttpResponse.json(states[state])));
  const { router } = renderRoute(from);

  expect(await screen.findByRole("heading", { level: 1, name: heading })).toBeInTheDocument();
  expect(router.state.location.pathname).toBe(to);
});

test("the guard shows a loading text until the state comes", async () => {
  renderRoute("/");

  expect(screen.getByText("Loading…")).toBeInTheDocument();
  expect(await screen.findByRole("heading", { level: 1, name: "Overview" })).toBeInTheDocument();
});

test("a failed refetch keeps the page", async () => {
  const { queryClient } = renderRoute("/");
  await screen.findByRole("heading", { level: 1, name: "Overview" });
  server.use(http.get("*/api/auth/state", () => HttpResponse.error()));

  await act(async () => {
    await queryClient.refetchQueries({ queryKey: authStateQuery.queryKey });
    // Let React render the new query state.
    await new Promise((resolve) => setTimeout(resolve, 50));
  });

  expect(queryClient.getQueryState(authStateQuery.queryKey)?.status).toBe("error");
  expect(screen.getByRole("heading", { level: 1, name: "Overview" })).toBeInTheDocument();
});

test("an auth state error shows the error page", async () => {
  server.use(
    http.get("*/api/auth/state", () =>
      HttpResponse.json({ error: "Internal Server Error", detail: "Database is locked" }, { status: 500 }),
    ),
  );
  renderRoute("/");

  expect(await screen.findByRole("heading", { name: "Something went wrong" })).toBeInTheDocument();
  expect(screen.getByText("Database is locked")).toBeInTheDocument();
});

test("redirecting from a protected page to /login returns to that page after login", async () => {
  let loggedIn = false;
  server.use(
    http.get("*/api/auth/state", () =>
      HttpResponse.json({
        setup_required: false,
        logged_in: loggedIn,
        has_passkeys: false,
        idle_timeout_seconds: 300,
        expires_at: loggedIn ? "2026-01-01T00:05:00Z" : null,
      }),
    ),
    http.post("*/api/auth/login", () => {
      loggedIn = true;
      return HttpResponse.json({
        setup_required: false,
        logged_in: true,
        has_passkeys: false,
        idle_timeout_seconds: 300,
        expires_at: "2026-01-01T00:05:00Z",
        tab_token: "returned-tab-tok",
      });
    }),
  );

  const user = userEvent.setup();
  const { router } = renderRoute("/settings");
  await screen.findByRole("heading", { level: 1, name: "Log in" });

  await user.type(screen.getByLabelText("Password"), "a-long-password");
  await user.type(screen.getByLabelText("TOTP code"), "123456");
  await user.click(screen.getByRole("button", { name: "Log in" }));

  expect(await screen.findByRole("heading", { level: 1, name: "Settings" })).toBeInTheDocument();
  expect(router.state.location.pathname).toBe("/settings");
  expect(getTabToken()).toBe("returned-tab-tok");
});

test("Layout renders an opaque privacy cover when the tab is hidden", async () => {
  renderRoute("/");
  await screen.findByRole("heading", { level: 1, name: "Overview" });
  expect(screen.queryByTestId("privacy-cover")).not.toBeInTheDocument();

  act(() => {
    Object.defineProperty(document, "hidden", { configurable: true, value: true });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  expect(screen.getByTestId("privacy-cover")).toBeInTheDocument();

  act(() => {
    Object.defineProperty(document, "hidden", { configurable: true, value: false });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  expect(await screen.findByRole("heading", { level: 1, name: "Overview" })).toBeInTheDocument();
});

test("Layout locks and redirects to /login after 5 minutes hidden", async () => {
  const { router } = renderRoute("/settings");
  await screen.findByRole("heading", { level: 1, name: "Settings" });
  server.use(http.get("*/api/auth/state", () => HttpResponse.json({ setup_required: false, logged_in: false })));

  const now = Date.now();
  const spy = vi.spyOn(Date, "now").mockReturnValue(now);
  act(() => {
    Object.defineProperty(document, "hidden", { configurable: true, value: true });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  spy.mockReturnValue(now + 300_000);
  act(() => {
    Object.defineProperty(document, "hidden", { configurable: true, value: false });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  spy.mockRestore();

  expect(await screen.findByRole("heading", { level: 1, name: "Log in" })).toBeInTheDocument();
  expect(router.state.location.pathname).toBe("/login");
});

test("explicit Log out on /settings resets the return path so the next login opens Overview", async () => {
  let loggedIn = true;
  server.use(
    http.get("*/api/auth/state", () =>
      HttpResponse.json({
        setup_required: false,
        logged_in: loggedIn,
        has_passkeys: false,
        idle_timeout_seconds: 300,
        expires_at: loggedIn ? "2026-01-01T00:05:00Z" : null,
      }),
    ),
    http.post("*/api/auth/logout", () => {
      loggedIn = false;
      return new HttpResponse(null, { status: 204 });
    }),
    http.post("*/api/auth/login", () => {
      loggedIn = true;
      return HttpResponse.json({
        setup_required: false,
        logged_in: true,
        has_passkeys: false,
        idle_timeout_seconds: 300,
        expires_at: "2026-01-01T00:05:00Z",
        tab_token: "fresh-tok",
      });
    }),
  );

  const user = userEvent.setup();
  const { router } = renderRoute("/settings");
  await screen.findByRole("heading", { level: 1, name: "Settings" });

  await user.click(screen.getByRole("button", { name: "Log out" }));
  await screen.findByRole("heading", { level: 1, name: "Log in" });

  await user.type(screen.getByLabelText("Password"), "a-long-password");
  await user.type(screen.getByLabelText("TOTP code"), "123456");
  await user.click(screen.getByRole("button", { name: "Log in" }));

  expect(await screen.findByRole("heading", { level: 1, name: "Overview" })).toBeInTheDocument();
  expect(router.state.location.pathname).toBe("/");
});
