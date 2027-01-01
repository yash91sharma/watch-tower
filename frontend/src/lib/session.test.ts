import { QueryClient } from "@tanstack/react-query";
import { expect, test, vi } from "vitest";

import { authStateQuery } from "@/api/queries";
import { clearTabToken, getTabToken, setTabToken } from "@/api/tabToken";
import { lockToLogin, saveLogin, safeReturnPath } from "@/lib/session";

test("tab token stays in RAM only, never in sessionStorage or localStorage", () => {
  expect(getTabToken()).toBeNull();

  setTabToken("secret-tab-token");
  expect(getTabToken()).toBe("secret-tab-token");
  expect(sessionStorage.length).toBe(0);
  expect(localStorage.length).toBe(0);

  clearTabToken();
  expect(getTabToken()).toBeNull();
});

test("safeReturnPath allows only safe internal app routes", () => {
  expect(safeReturnPath("/containers/web/logs?tail=100")).toBe("/containers/web/logs?tail=100");
  expect(safeReturnPath("/settings")).toBe("/settings");
  expect(safeReturnPath("/")).toBe("/");
  expect(safeReturnPath(undefined)).toBe("/");
  expect(safeReturnPath(null)).toBe("/");
  expect(safeReturnPath(123)).toBe("/");
  expect(safeReturnPath("")).toBe("/");
  expect(safeReturnPath("https://evil.example/x")).toBe("/");
  expect(safeReturnPath("//evil.example/x")).toBe("/");
  expect(safeReturnPath("/login")).toBe("/");
  expect(safeReturnPath("/login?next=/")).toBe("/");
  expect(safeReturnPath("/setup")).toBe("/");
  expect(safeReturnPath("/bad path")).toBe("/");
  expect(safeReturnPath("/bad\\path")).toBe("/");
});

test("lockToLogin clears the token and the session cache, then opens Login with the state", () => {
  setTabToken("tab-token");
  const queryClient = new QueryClient();
  queryClient.setQueryData(["overview"], { secret: true });
  const navigate = vi.fn();

  lockToLogin(queryClient, navigate, { from: "/settings" });

  expect(getTabToken()).toBeNull();
  expect(queryClient.getQueryData(["overview"])).toBeUndefined();
  expect(queryClient.getQueryData(authStateQuery.queryKey)?.logged_in).toBe(false);
  expect(navigate).toHaveBeenCalledWith("/login", { replace: true, state: { from: "/settings" } });
});

test("saveLogin keeps the tab token in RAM and the auth state, without the token, in the cache", () => {
  const queryClient = new QueryClient();
  const state = {
    setup_required: false,
    logged_in: true,
    has_passkeys: true,
    idle_timeout_seconds: 300,
    expires_at: "2026-01-01T00:05:00Z",
  };

  saveLogin(queryClient, { ...state, tab_token: "new-token" });

  expect(getTabToken()).toBe("new-token");
  expect(queryClient.getQueryData(authStateQuery.queryKey)).toEqual(state);
});
