import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { expect, test } from "vitest";

import { renderRoute } from "@/test/render";
import { server } from "@/test/server";

test.each([
  ["/", "Overview"],
  ["/apps", "Apps"],
  ["/containers/web", "web"],
  ["/containers/web/logs", "Logs: web"],
  ["/settings", "Settings"],
])("route %s renders its page in the layout", async (path, heading) => {
  renderRoute(path);

  expect(await screen.findByRole("heading", { level: 1, name: heading })).toBeInTheDocument();
  const nav = screen.getByRole("navigation", { name: "Main" });
  expect(within(nav).getByRole("link", { name: "Overview" })).toHaveAttribute("href", "/");
  expect(within(nav).getByRole("link", { name: "Apps" })).toHaveAttribute("href", "/apps");
  expect(within(nav).getByRole("link", { name: "Settings" })).toHaveAttribute("href", "/settings");
  // Log out is not a page, so it is in the header but not in the nav.
  expect(within(screen.getByRole("banner")).getByRole("button", { name: "Log out" })).toBeInTheDocument();
  expect(within(nav).queryByRole("button", { name: "Log out" })).not.toBeInTheDocument();
});

test.each([
  ["/setup", "Set up Watch Tower", { setup_required: true, logged_in: false }],
  ["/login", "Log in", { setup_required: false, logged_in: false }],
])("route %s renders with no nav", async (path, heading, state) => {
  server.use(http.get("*/api/auth/state", () => HttpResponse.json(state)));
  renderRoute(path);

  expect(await screen.findByRole("heading", { level: 1, name: heading })).toBeInTheDocument();
  expect(screen.queryByRole("navigation")).not.toBeInTheDocument();
});

test("an unknown path shows the not-found page", async () => {
  renderRoute("/no/such/page");

  expect(await screen.findByRole("heading", { name: "Page not found" })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Open the home page" })).toHaveAttribute("href", "/");
});

test("the nav marks the link of the open page", async () => {
  renderRoute("/settings");

  expect(await screen.findByRole("link", { name: "Settings" })).toHaveAttribute("aria-current", "page");
  expect(screen.getByRole("link", { name: "Overview" })).not.toHaveAttribute("aria-current");
  expect(screen.getByRole("link", { name: "Apps" })).not.toHaveAttribute("aria-current");
});

test("a click on the logo opens the overview", async () => {
  const user = userEvent.setup();
  const { router } = renderRoute("/settings");

  await user.click(await screen.findByRole("link", { name: "WT" }));

  expect(router.state.location.pathname).toBe("/");
  expect(await screen.findByRole("heading", { level: 1, name: "Overview" })).toBeInTheDocument();
});

test.each([
  ["/", "Overview · WT"],
  ["/apps", "Apps · WT"],
  ["/containers/web", "web · WT"],
  ["/containers/web/logs", "Logs · web · WT"],
  ["/settings", "Settings · WT"],
  ["/no/such/page", "Page not found · WT"],
])("route %s sets the browser tab title %s", async (path, title) => {
  renderRoute(path);

  await waitFor(() => {
    expect(document.title).toBe(title);
  });
});

test.each([
  ["/setup", "Set up · WT", { setup_required: true, logged_in: false }],
  ["/login", "Log in · WT", { setup_required: false, logged_in: false }],
])("route %s sets the browser tab title %s", async (path, title, state) => {
  server.use(http.get("*/api/auth/state", () => HttpResponse.json(state)));
  renderRoute(path);

  await waitFor(() => {
    expect(document.title).toBe(title);
  });
});

test("on a phone, the main nav is a tab bar at the bottom, with an icon on each tab", async () => {
  renderRoute("/apps");
  await screen.findByRole("heading", { level: 1, name: "Apps" });

  // jsdom has no CSS: the test checks the classes. A phone gets the bar, md and up the header nav.
  const nav = screen.getByRole("navigation", { name: "Main" });
  expect(nav).toHaveClass("fixed", "inset-x-0", "bottom-0", "pb-[env(safe-area-inset-bottom)]", "md:static");
  for (const link of within(nav).getAllByRole("link")) {
    expect(link.querySelector("svg")).not.toBeNull();
    expect(link).toHaveClass("h-16", "flex-1", "md:h-7");
  }
  // The page leaves space for the bar, and the header leaves space for the status bar.
  expect(screen.getByRole("contentinfo").parentElement).toHaveClass("max-md:pb-tabbar");
  expect(screen.getByRole("banner")).toHaveClass("pt-[env(safe-area-inset-top)]");
});
