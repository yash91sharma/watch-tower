import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { delay, http, HttpResponse } from "msw";
import { beforeEach, expect, test } from "vitest";

import type { AlertConfig } from "@/api/types";
import { openContainerSections } from "@/test/containerSections";
import { alertConfig, containerDetail } from "@/test/fixtures";
import { renderRoute } from "@/test/render";
import { server } from "@/test/server";

let saved: unknown[] = [];

// A fake backend that keeps the alert settings.
function start(config: Partial<AlertConfig> = {}) {
  let current = alertConfig(config);
  server.use(
    http.get("*/api/containers/:name", () => HttpResponse.json(containerDetail({ alert_config: current }))),
    http.put("*/api/containers/:name/alert-config", async ({ request }) => {
      const body = (await request.json()) as Record<string, string>;
      saved.push(body);
      current = alertConfig({ alert_errors: body.alert_errors === "false" ? false : null });
      return HttpResponse.json(current);
    }),
  );
  const user = userEvent.setup();
  renderRoute("/containers/web");
  return user;
}

// The page. The Save bar is not in the section.
async function page() {
  await screen.findByRole("region", { name: "Traffic alerts" });
  return screen;
}

beforeEach(() => {
  openContainerSections();
  saved = [];
});

test("with no overrides the page shows the 4 alerts on and the defaults of the preset", async () => {
  start();
  const form = await page();

  for (const label of ["Server errors", "Slow responses", "Error lines", "Failed logins"]) {
    const select = form.getByLabelText(`${label} alert`);
    expect(select).toHaveDisplayValue("On");
    expect(within(select).getAllByRole("option").map((option) => option.textContent)).toEqual(["On", "Off"]);
  }
  expect(form.getByLabelText("Server errors: limit (%)")).toHaveAttribute("placeholder", "Default (10%)");
  expect(form.getByLabelText("Server errors: minimum requests")).toHaveAttribute("placeholder", "Default (20)");
  expect(form.getByLabelText("Slow responses: p95 limit (ms)")).toHaveAttribute(
    "placeholder",
    "Default (3× normal, at least 1.0 s)",
  );
  expect(form.getByLabelText("Error lines: limit in 10 min")).toHaveAttribute("placeholder", "Default (20, and 5× normal)");
  expect(form.getByLabelText("Failed logins: limit in 10 min")).toHaveAttribute(
    "placeholder",
    "Default (50, and 5× normal)",
  );
});

test("save sends the text of each input", async () => {
  const user = start();
  const form = await page();

  await user.selectOptions(form.getByLabelText("Server errors alert"), "Off");
  await user.type(form.getByLabelText("Server errors: limit (%)"), "2.5");
  await user.type(form.getByLabelText("Slow responses: p95 limit (ms)"), "800");
  await user.click(form.getByRole("button", { name: "Save" }));

  expect(await form.findByText("Saved.")).toBeInTheDocument();
  expect(saved).toEqual([
    {
      alert_errors: "false",
      alert_slow: "",
      alert_log_errors: "",
      alert_auth: "",
      alert_error_percent: "2.5",
      alert_min_requests: "",
      alert_p95_ms: "800",
      alert_error_lines: "",
      alert_failed_logins: "",
    },
  ]);
  expect(form.getByLabelText("Server errors alert")).toHaveDisplayValue("Off");
  expect(form.getByRole("button", { name: "Save" })).toBeDisabled();
});

test("after Save the new value shows at once, before the refetch ends", async () => {
  const user = start();
  const form = await page();
  server.use(http.get("*/api/containers/:name", () => delay("infinite")));

  await user.selectOptions(form.getByLabelText("Server errors alert"), "Off");
  await user.click(form.getByRole("button", { name: "Save" }));

  expect(await form.findByText("Saved.")).toBeInTheDocument();
  expect(form.getByLabelText("Server errors alert")).toHaveDisplayValue("Off");
  expect(form.queryByText("Unsaved changes")).not.toBeInTheDocument();
});

test("the saved values show in the inputs, and Discard gives them back", async () => {
  const user = start({ alert_slow: false, alert_auth: true, alert_failed_logins: 30 });
  const form = await page();

  expect(form.getByLabelText("Slow responses alert")).toHaveDisplayValue("Off");
  expect(form.getByLabelText("Failed logins alert")).toHaveDisplayValue("On");
  expect(form.getByLabelText("Failed logins: limit in 10 min")).toHaveValue("30");

  await user.clear(form.getByLabelText("Failed logins: limit in 10 min"));
  expect(form.getByText("Unsaved changes")).toBeInTheDocument();
  await user.click(form.getByRole("button", { name: "Discard" }));

  expect(form.getByLabelText("Failed logins: limit in 10 min")).toHaveValue("30");
});

test("save shows the backend field errors", async () => {
  const user = start();
  server.use(
    http.put("*/api/containers/:name/alert-config", () =>
      HttpResponse.json(
        { error: "Unprocessable Entity", detail: [{ field: "alert_p95_ms", message: "Input should be greater than or equal to 1" }] },
        { status: 422 },
      ),
    ),
  );
  const form = await page();

  await user.type(form.getByLabelText("Slow responses: p95 limit (ms)"), "0");
  await user.click(form.getByRole("button", { name: "Save" }));

  expect(
    await form.findByText(/Slow responses: p95 limit \(ms\): Input should be greater than or equal to 1/),
  ).toBeInTheDocument();
});

test("both alert sections say when the traffic and log alerts are off in Settings", async () => {
  start({ note: "The traffic and log alerts are off in Settings." });
  const form = await page();

  expect(form.getAllByText("The traffic and log alerts are off in Settings.")).toHaveLength(2);
});

test("each input has an (i) that tells what it does, when and why to change it, and its default", async () => {
  // A number of the app hides the placeholder, so the popup must show the default.
  const user = start({ alert_error_percent: 25 });
  const form = await page();

  for (const [label, note] of [
    ["Server errors alert", null],
    ["Server errors: limit (%)", "Default (10%)"],
    ["Server errors: minimum requests", "Default (20)"],
    ["Slow responses alert", null],
    ["Slow responses: p95 limit (ms)", "Default (3× normal, at least 1.0 s)"],
    ["Error lines alert", null],
    ["Error lines: limit in 10 min", "Default (20, and 5× normal)"],
    ["Failed logins alert", null],
    ["Failed logins: limit in 10 min", "Default (50, and 5× normal)"],
  ] as const) {
    await user.click(form.getByRole("button", { name: `About ${label}` }));
    const help = await screen.findByRole("dialog", { name: label });
    for (const term of ["What it does", "When to change it", "Why"]) expect(help).toHaveTextContent(term);
    if (note === null) expect(help).not.toHaveTextContent("Default (");
    else expect(within(help).getByText(note)).toBeInTheDocument();
    await user.keyboard("{Escape}");
  }
});
