import { act, render, screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { expect, test, vi } from "vitest";

import { version } from "../package.json";

import { containersQuery } from "@/api/queries";
import { setTabToken } from "@/api/tabToken";
import { App, queryClient } from "@/App";
import { notificationsOut } from "@/test/fixtures";
import { server } from "@/test/server";
import { FakeSse } from "@/test/sse";

test("the app renders the container list at /", async () => {
  render(<App />);

  expect(await screen.findByRole("heading", { level: 1, name: "Overview" })).toBeInTheDocument();
});

test("a 401 in the app opens the login page", async () => {
  server.use(
    http.get("*/api/containers", () =>
      HttpResponse.json({ error: "Unauthorized", detail: "Log in first" }, { status: 401 }),
    ),
    http.get("*/api/auth/state", () => HttpResponse.json({ setup_required: false, logged_in: false })),
  );

  render(<App />);

  expect(await screen.findByRole("heading", { level: 1, name: "Log in" })).toBeInTheDocument();
  expect(window.location.pathname).toBe("/login");
  expect(queryClient.getQueryData(containersQuery.queryKey)).toBeUndefined();
});

test("a 401 clears cached container data from memory", async () => {
  queryClient.clear();
  queryClient.setQueryData(containersQuery.queryKey, [{ label: "media", project: "media", update: "none", containers: [] }]);
  let loggedIn = true;
  server.use(
    http.get("*/api/metrics/overview", () => {
      loggedIn = false;
      return HttpResponse.json({ error: "Unauthorized", detail: "Log in first" }, { status: 401 });
    }),
    http.get("*/api/auth/state", () => HttpResponse.json({ setup_required: false, logged_in: loggedIn })),
  );

  render(<App />);

  expect(await screen.findByRole("heading", { level: 1, name: "Log in" })).toBeInTheDocument();
  expect(loggedIn).toBe(false);
  expect(queryClient.getQueryData(containersQuery.queryKey)).toBeUndefined();
});

test("the footer shows the app version from package.json", async () => {
  render(<App />);

  const footer = await screen.findByRole("contentinfo");
  expect(footer).toHaveTextContent(`WT v${version}`);
});

test("a return to the tab gets the data 1 time: from the event stream, not from the window focus too", async () => {
  let requests = 0;
  server.use(
    http.get("*/api/notifications", () => {
      requests += 1;
      return HttpResponse.json(notificationsOut());
    }),
  );
  const show = (state: "hidden" | "visible") => {
    vi.spyOn(document, "hidden", "get").mockReturnValue(state === "hidden");
    vi.spyOn(document, "visibilityState", "get").mockReturnValue(state);
    document.dispatchEvent(new Event("visibilitychange", { bubbles: true }));
  };
  queryClient.clear();
  render(<App />);
  await screen.findByRole("contentinfo");
  await waitFor(() => {
    expect(FakeSse.instances).toHaveLength(1);
  });
  setTabToken("tok");
  requests = 0;

  act(() => {
    show("hidden");
  });
  act(() => {
    show("visible");
  });
  await waitFor(() => {
    expect(FakeSse.instances).toHaveLength(2);
  });
  await act(() => new Promise((resolve) => setTimeout(resolve, 200)));
  vi.restoreAllMocks();

  expect(requests).toBe(1);
});
