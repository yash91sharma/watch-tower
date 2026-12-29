// Accessibility: each control on each page has a name (a label, text or aria-label).
// Axe in the E2E tests (16.18) checks contrast and the rest in a real browser.
import { screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { beforeEach, expect, test } from "vitest";

import { openContainerSections } from "@/test/containerSections";
import { container, containerDetail, history, overview } from "@/test/fixtures";
import { setDesktop } from "@/test/media";
import { stubBrowserPasskeys } from "@/test/passkeys";
import { renderRoute } from "@/test/render";
import { server } from "@/test/server";
import { openSettingsSections } from "@/test/settings";

// The sections of the Settings and container pages open only on a click: open all of them first.
beforeEach(() => {
  openContainerSections();
  openSettingsSections();
});

const ROLES = ["button", "link", "textbox", "searchbox", "checkbox", "combobox", "spinbutton"] as const;

function expectNamedControls() {
  for (const role of ROLES) {
    const all = screen.queryAllByRole(role);
    const named = screen.queryAllByRole(role, { name: /\S/ });
    expect(named, `each ${role} has a name`).toHaveLength(all.length);
  }
}

test.each([
  ["/", "Overview"],
  ["/apps", "Apps"],
  ["/containers/web", "web"],
  ["/containers/web/logs", "Logs: web"],
  ["/settings", "Settings"],
])("all controls on %s have a name", async (path, heading) => {
  server.use(
    http.get("*/api/containers", () =>
      HttpResponse.json([{ project: null, label: "Other", update: "none", containers: [container()] }]),
    ),
    http.get("*/api/containers/:name", () =>
      HttpResponse.json(
        containerDetail({
          source_confirmed: false,
          update: {
            from_version: "1",
            to_version: "2",
            severity: "normal",
            summary: "",
            summary_status: "none",
            severity_reason: "",
            release_notes: "",
          },
        }),
      ),
    ),
  );
  renderRoute(path);
  await screen.findByRole("heading", { level: 1, name: heading });
  await screen.findAllByRole("button");

  expectNamedControls();
});

test.each([
  ["/login", { setup_required: false, logged_in: false, has_passkeys: false }, "Log in"],
  ["/login", { setup_required: false, logged_in: false, has_passkeys: true }, "Log in"],
  ["/setup", { setup_required: true, logged_in: false, has_passkeys: false }, "Set up Watch Tower"],
])("all controls on %s have a name", async (path, state, heading) => {
  stubBrowserPasskeys();
  server.use(http.get("*/api/auth/state", () => HttpResponse.json(state)));
  renderRoute(path);
  await screen.findByRole("heading", { level: 1, name: heading });
  if (state.has_passkeys) {
    await screen.findByRole("button", { name: "Use a passkey" });
  }

  expectNamedControls();
});

test("all controls in the open sidebar have a name", async () => {
  setDesktop(true);
  server.use(
    http.get("*/api/containers", () =>
      HttpResponse.json([{ project: null, label: "Other", update: "none", containers: [container()] }]),
    ),
  );
  renderRoute("/containers/web/logs");
  await screen.findByRole("link", { name: "Details" });

  expectNamedControls();
});

test.each([
  ["/", "Overview"],
  ["/apps", "Apps"],
  ["/containers/web", "web"],
])("all controls on %s with traffic data have a name", async (path, heading) => {
  const time = "2026-01-01T00:00:00Z";
  const marker = { time: 1767225600, kind: "update" as const, label: "Updated 1.8 → 1.9", worse: true };
  const traffic = {
    title: "Traffic (24 h)",
    tiles: [{ key: "requests", label: "Requests", value_label: "10", app_label: "web: 10", path: "/containers/web" }],
    least_used_label: null,
  };
  const top = [
    { text: "boom", source: "log" as const, count: 1, first_seen: time, last_seen: time, new: true, logs_path: "/containers/web/logs" },
  ];
  server.use(
    http.get("*/api/metrics/overview", () => HttpResponse.json(overview({ traffic }))),
    http.get("*/api/containers", () =>
      HttpResponse.json([
        {
          project: null,
          label: "Other",
          update: "none",
          containers: [container({ traffic: { label: "1/min · 0.0%", short_label: "1/min", alert: true, requests: [1] } })],
        },
      ]),
    ),
    http.get("*/api/metrics/containers/:name/traffic", () => HttpResponse.json(history({ markers: [marker] }))),
    http.get("*/api/metrics/containers/:name/errors", () => HttpResponse.json({ history: history(), top })),
  );
  renderRoute(path);
  await screen.findByRole("heading", { level: 1, name: heading });
  await screen.findAllByRole("button");
  if (path === "/containers/web") await screen.findByRole("link", { name: "Show lines" });

  expectNamedControls();
});
