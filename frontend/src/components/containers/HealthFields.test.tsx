import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { delay, http, HttpResponse } from "msw";
import { beforeEach, expect, test } from "vitest";

import type { HealthConfig, Uptime } from "@/api/types";
import { openContainerSections } from "@/test/containerSections";
import { containerDetail, healthConfig } from "@/test/fixtures";
import { renderRoute } from "@/test/render";
import { server } from "@/test/server";

const URL = "http://web:8080/health";
const DOWN: Uptime = { state: "down", label: "Down", detail: "HTTP 502", last_checked: "2026-01-01T00:00:00Z" };

let saved: unknown[] = [];
let checks = 0;

// A fake backend that keeps the health config. "Check now" gives `checkResult`.
function start(config: Partial<HealthConfig> = {}, uptime: Uptime | null = null, checkResult: Uptime = DOWN) {
  let current = healthConfig(config);
  let currentUptime = uptime;
  server.use(
    http.get("*/api/containers/:name", () =>
      HttpResponse.json(containerDetail({ health_config: current, uptime: currentUptime })),
    ),
    http.put("*/api/containers/:name/health-config", async ({ request }) => {
      const body = (await request.json()) as Record<string, string>;
      saved.push(body);
      current = healthConfig({ uptime_url: body.uptime_url === "" ? null : body.uptime_url });
      return HttpResponse.json(current);
    }),
    http.post("*/api/containers/:name/uptime-check", () => {
      checks += 1;
      currentUptime = checkResult;
      return HttpResponse.json(checkResult);
    }),
  );
  const user = userEvent.setup();
  renderRoute("/containers/web");
  return user;
}

// The page. The Save bar is not in the section.
async function page() {
  await screen.findByRole("region", { name: "Health checks" });
  return screen;
}

beforeEach(() => {
  openContainerSections();
  saved = [];
  checks = 0;
});

test("with no overrides the section shows the defaults and no uptime check", async () => {
  start();
  const form = await page();

  expect(form.getByLabelText("Uptime check: URL")).toHaveValue("");
  const interval = form.getByLabelText("Uptime check: interval");
  expect(within(interval).getAllByRole("option").map((option) => option.textContent)).toEqual([
    "Default (6 h)",
    "30 min",
    "1 h",
    "6 h",
    "12 h",
    "24 h",
  ]);
  expect(form.getByLabelText("Uptime check: failures before alert")).toHaveAttribute("placeholder", "Default (3)");
  expect(form.getByLabelText("Crash alert")).toHaveDisplayValue("Default (on)");
  expect(form.getByLabelText("Crash alert: wait (minutes)")).toHaveAttribute("placeholder", "Default (5 min)");
  expect(form.getByText("No uptime check. Enter a URL to check the app.")).toBeInTheDocument();
  expect(form.queryByRole("button", { name: "Check now" })).not.toBeInTheDocument();
});

test("save sends the text of each input", async () => {
  const user = start();
  const form = await page();

  await user.type(form.getByLabelText("Uptime check: URL"), URL);
  await user.selectOptions(form.getByLabelText("Uptime check: interval"), "30 min");
  await user.type(form.getByLabelText("Uptime check: failures before alert"), "2");
  await user.selectOptions(form.getByLabelText("Crash alert"), "Off");
  await user.type(form.getByLabelText("Crash alert: wait (minutes)"), "10");
  await user.click(form.getByRole("button", { name: "Save" }));

  expect(await form.findByText("Saved.")).toBeInTheDocument();
  expect(saved).toEqual([
    {
      uptime_url: URL,
      uptime_interval_minutes: "30",
      uptime_failures: "2",
      crash_alert: "false",
      crash_wait_minutes: "10",
    },
  ]);
  expect(form.getByRole("button", { name: "Save" })).toBeDisabled();
});

test("after Save the new value shows at once, before the refetch ends", async () => {
  const user = start({ uptime_url: "http://old:8080/" });
  const form = await page();
  server.use(http.get("*/api/containers/:name", () => delay("infinite")));

  await user.clear(form.getByLabelText("Uptime check: URL"));
  await user.type(form.getByLabelText("Uptime check: URL"), URL);
  await user.click(form.getByRole("button", { name: "Save" }));

  expect(await form.findByText("Saved.")).toBeInTheDocument();
  expect(form.getByLabelText("Uptime check: URL")).toHaveValue(URL);
  expect(form.queryByText("Unsaved changes")).not.toBeInTheDocument();
});

test("the saved overrides show in the inputs", async () => {
  start({ uptime_url: URL, uptime_interval_minutes: 720, uptime_failures: 1, crash_alert: true, crash_wait_minutes: 9 });
  const form = await page();

  expect(form.getByLabelText("Uptime check: URL")).toHaveValue(URL);
  expect(form.getByLabelText("Uptime check: interval")).toHaveDisplayValue("12 h");
  expect(form.getByLabelText("Uptime check: failures before alert")).toHaveValue("1");
  expect(form.getByLabelText("Crash alert")).toHaveDisplayValue("On");
  expect(form.getByLabelText("Crash alert: wait (minutes)")).toHaveValue("9");
  // A new URL: no result before the first check.
  expect(form.getByText("WT checks the URL in about 2 minutes.")).toBeInTheDocument();
});

test("save shows the backend field errors", async () => {
  const user = start();
  server.use(
    http.put("*/api/containers/:name/health-config", () =>
      HttpResponse.json(
        {
          error: "Unprocessable Entity",
          detail: [{ field: "uptime_url", message: "This host is not allowed" }],
        },
        { status: 422 },
      ),
    ),
  );
  const form = await page();

  await user.type(form.getByLabelText("Uptime check: URL"), "http://localhost/");
  await user.click(form.getByRole("button", { name: "Save" }));

  expect(await form.findByText(/Uptime check: URL: This host is not allowed/)).toBeInTheDocument();
});

test("the last result shows, and check now runs the check", async () => {
  const pending: Uptime = { state: "pending", label: "Uptime pending", detail: null, last_checked: null };
  const user = start({ uptime_url: URL }, pending);
  const form = await page();
  expect(form.getByText("Uptime pending")).toBeInTheDocument();

  await user.click(form.getByRole("button", { name: "Check now" }));

  expect(checks).toBe(1);
  await waitFor(() => {
    expect(form.getByText(/Down · HTTP 502/)).toBeInTheDocument();
  });
});

test("with a changed URL, Check now is off until the save, because it checks the saved URL", async () => {
  const up: Uptime = { state: "up", label: "Up", detail: "HTTP 200", last_checked: "2026-01-01T00:00:00Z" };
  const user = start({ uptime_url: "http://old:8080/" }, up);
  const form = await page();
  expect(form.getByRole("button", { name: "Check now" })).toBeEnabled();

  await user.clear(form.getByLabelText("Uptime check: URL"));
  await user.type(form.getByLabelText("Uptime check: URL"), URL);

  expect(form.getByRole("button", { name: "Check now" })).toBeDisabled();
  expect(form.getByText("Save the URL to check it.")).toBeInTheDocument();
  // The result of the old URL must not look like the result of the new one.
  expect(form.queryByText(/HTTP 200/)).not.toBeInTheDocument();

  await user.click(form.getByRole("button", { name: "Save" }));
  await waitFor(() => {
    expect(form.getByRole("button", { name: "Check now" })).toBeEnabled();
  });
  expect(form.queryByText("Save the URL to check it.")).not.toBeInTheDocument();
});

test("discard puts back the saved values", async () => {
  const user = start();
  const form = await page();

  await user.type(form.getByLabelText("Uptime check: URL"), URL);
  expect(form.getByText("Unsaved changes")).toBeInTheDocument();
  await user.click(form.getByRole("button", { name: "Discard" }));

  expect(form.getByLabelText("Uptime check: URL")).toHaveValue("");
  expect(form.queryByText("Unsaved changes")).not.toBeInTheDocument();
});

test("each name shows one time: the labels are the same as on the Settings page", async () => {
  start();
  const form = await page();

  expect(form.getAllByText("Crash alert")).toHaveLength(1);
});

test("each input has an (i) that tells what it does, when and why to change it, and its default", async () => {
  // A value of the app hides the placeholder, so the popup must show the default.
  const user = start({ uptime_failures: 1, crash_wait_minutes: 9 });
  const form = await page();

  for (const [label, note] of [
    ["Uptime check: URL", null],
    ["Uptime check: interval", "Default (6 h)"],
    ["Uptime check: failures before alert", "Default (3)"],
    ["Crash alert", "Default (on)"],
    ["Crash alert: wait (minutes)", "Default (5 min)"],
  ] as const) {
    await user.click(form.getByRole("button", { name: `About ${label}` }));
    const help = await screen.findByRole("dialog", { name: label });
    for (const term of ["What it does", "When to change it", "Why"]) expect(help).toHaveTextContent(term);
    if (note === null) expect(help).not.toHaveTextContent("Default (");
    else expect(within(help).getByText(note)).toBeInTheDocument();
    await user.keyboard("{Escape}");
  }
});
