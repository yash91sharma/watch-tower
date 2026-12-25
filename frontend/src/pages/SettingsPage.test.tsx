import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { beforeEach, expect, test } from "vitest";

import { settingsOut } from "@/test/fixtures";
import { renderRoute } from "@/test/render";
import { server } from "@/test/server";
import { openSettingsSections } from "@/test/settings";

// Most tests use the controls: all sections are open. The tests of the sections clear the storage first.
beforeEach(() => {
  openSettingsSections();
});

test("the form shows the values", async () => {
  renderRoute("/settings");

  expect(await screen.findByLabelText("Check interval (hours)")).toHaveValue("24");
  expect(screen.getByLabelText("Restart loop: restarts")).toHaveValue("3");
  expect(screen.getByLabelText("Restart loop: window (minutes)")).toHaveValue("10");
  expect(screen.getByLabelText("LLM URL")).toHaveValue("");
  expect(screen.getByLabelText("LLM model")).toHaveValue("");
  expect(screen.queryByLabelText(/ntfy/i)).not.toBeInTheDocument();
  expect(screen.queryByLabelText(/WT URL/i)).not.toBeInTheDocument();
});

test("each secret shows as set or not set", async () => {
  renderRoute("/settings");

  const secrets = within(await screen.findByRole("region", { name: "Secrets" }));
  const row = (name: string) => {
    const item = secrets.getByText(name).closest("li");
    if (!item) throw new Error(`No row for ${name}`);
    return item;
  };
  expect(within(row("GitHub token")).getByText("not set")).toHaveAttribute("data-variant", "outline");
  expect(within(row("Push token")).getByText("set")).toHaveAttribute("data-variant", "success");
  expect(within(row("Secret key")).getByText("not set")).toHaveAttribute("data-variant", "outline");
  expect(secrets.queryByText("LLM API key")).not.toBeInTheDocument();
  // The LLM section shows the state of the LLM API key.
  const llm = within(screen.getByRole("region", { name: "LLM" }));
  expect(llm.getByText("not set")).toHaveAttribute("data-variant", "outline");
  expect(secrets.queryByRole("textbox")).not.toBeInTheDocument();
});

test("save sends the values and says so", async () => {
  let body: unknown;
  server.use(
    http.put("*/api/settings", async ({ request }) => {
      body = await request.json();
      return HttpResponse.json(settingsOut());
    }),
  );
  const user = userEvent.setup();
  renderRoute("/settings");
  const interval = await screen.findByLabelText("Check interval (hours)");

  await user.clear(interval);
  await user.type(interval, "12");
  await user.type(screen.getByLabelText("LLM model"), "llama3");
  await user.click(screen.getByRole("button", { name: "Save" }));

  expect(await screen.findByText("Saved.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  expect(body).toEqual({
    check_interval_hours: "12",
    restart_count: "3",
    restart_window_minutes: "10",
    llm_url: "",
    llm_model: "llama3",
    metrics_interval_seconds: "10",
    alert_preset: "medium",
    traffic_alert_preset: "medium",
    uptime_interval_minutes: "360",
    uptime_failures: "3",
    crash_alert: "true",
    crash_wait_minutes: "5",
  });
});

test("system alerts preset select shows description and sends the choice", async () => {
  let body: unknown;
  server.use(
    http.put("*/api/settings", async ({ request }) => {
      body = await request.json();
      return HttpResponse.json(settingsOut());
    }),
  );
  const user = userEvent.setup();
  renderRoute("/settings");
  const select = await screen.findByLabelText("System alerts");

  expect(select).toHaveValue("medium");
  expect(screen.getByText("Balanced home-lab alerts.")).toBeInTheDocument();
  await user.selectOptions(select, "high");
  expect(screen.getByText("Sensitive alerts.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Save" }));

  expect(await screen.findByText("Saved.")).toBeInTheDocument();
  expect(body).toMatchObject({ alert_preset: "high" });
});

test("the traffic and log alerts preset shows its own texts and the access log status, and a save sends the choice", async () => {
  let body: unknown;
  server.use(
    http.put("*/api/settings", async ({ request }) => {
      body = await request.json();
      return HttpResponse.json(settingsOut());
    }),
  );
  const user = userEvent.setup();
  renderRoute("/settings");
  const select = await screen.findByLabelText("Traffic and log alerts");

  expect(select).toHaveValue("medium");
  expect(screen.getByText("Balanced alerts.")).toBeInTheDocument();
  expect(screen.getByText("No access log found. See the README.")).toBeInTheDocument();
  await user.selectOptions(select, "low");
  expect(screen.getByText("Alerts only on large problems.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Save" }));

  expect(await screen.findByText("Saved.")).toBeInTheDocument();
  expect(body).toMatchObject({ traffic_alert_preset: "low", alert_preset: "medium" });
});

test("the metrics interval is a select with the values of the API, and a save sends the choice", async () => {
  let body: unknown;
  server.use(
    http.get("*/api/settings", () => HttpResponse.json({ ...settingsOut(), metrics_intervals: [10, 30] })),
    http.put("*/api/settings", async ({ request }) => {
      body = await request.json();
      return HttpResponse.json(settingsOut());
    }),
  );
  const user = userEvent.setup();
  renderRoute("/settings");
  const select = await screen.findByLabelText("Metrics interval (seconds)");

  expect(within(select).getAllByRole("option").map((option) => option.textContent)).toEqual(["10", "30"]);
  expect(select).toHaveValue("10");
  await user.selectOptions(select, "30");
  await user.click(screen.getByRole("button", { name: "Save" }));

  expect(await screen.findByText("Saved.")).toBeInTheDocument();
  expect(body).toMatchObject({ metrics_interval_seconds: "30" });
});

test("save shows the backend field errors", async () => {
  server.use(
    http.put("*/api/settings", () =>
      HttpResponse.json(
        {
          error: "Unprocessable Content",
          detail: [
            { field: "check_interval_hours", message: "Give a number of 1 or more" },
            { field: "llm_url", message: "Give a valid http:// or https:// URL" },
          ],
        },
        { status: 422 },
      ),
    ),
  );
  const user = userEvent.setup();
  renderRoute("/settings");
  await user.type(await screen.findByLabelText("Check interval (hours)"), "0");

  await user.click(screen.getByRole("button", { name: "Save" }));

  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Some values are not correct:");
  expect(alert).toHaveTextContent("Check interval (hours): Give a number of 1 or more");
  expect(alert).toHaveTextContent("LLM URL: Give a valid http:// or https:// URL");
  expect(alert).not.toHaveTextContent("Unprocessable");
  expect(screen.queryByText("Saved.")).not.toBeInTheDocument();
});

test("a settings load error shows the API error", async () => {
  server.use(
    http.get("*/api/settings", () =>
      HttpResponse.json({ error: "Internal Server Error", detail: "An error occurred. See the WT log." }, { status: 500 }),
    ),
  );
  renderRoute("/settings");

  expect(await screen.findByRole("alert")).toHaveTextContent("An error occurred. See the WT log.");
});

test("Save is off until a value changes, and the sticky bar then says that there are unsaved changes", async () => {
  const user = userEvent.setup();
  renderRoute("/settings");
  const save = await screen.findByRole("button", { name: "Save" });

  expect(save).toBeDisabled();
  expect(screen.queryByText("Unsaved changes")).not.toBeInTheDocument();
  expect(save.closest(".sticky")).not.toBeNull();
  await user.type(screen.getByLabelText("LLM model"), "qwen");

  expect(save).toBeEnabled();
  expect(screen.getByText("Unsaved changes")).toBeInTheDocument();
});

test("Discard puts back the saved values", async () => {
  const user = userEvent.setup();
  renderRoute("/settings");
  const model = await screen.findByLabelText("LLM model");
  await user.type(model, "qwen");

  await user.click(screen.getByRole("button", { name: "Discard" }));

  expect(model).toHaveValue("");
  expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  expect(screen.queryByRole("button", { name: "Discard" })).not.toBeInTheDocument();
});

test("a link to another page with unsaved changes asks first", async () => {
  const user = userEvent.setup();
  const { router } = renderRoute("/settings");
  const model = await screen.findByLabelText("LLM model");
  await user.type(model, "qwen");
  const apps = within(screen.getByRole("navigation", { name: "Main" })).getByRole("link", { name: "Apps" });

  await user.click(apps);
  const dialog = await screen.findByRole("alertdialog", { name: "Leave without saving?" });
  await user.click(within(dialog).getByRole("button", { name: "Stay" }));

  expect(router.state.location.pathname).toBe("/settings");
  expect(model).toHaveValue("qwen");

  await user.click(apps);
  await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Leave" }));

  expect(router.state.location.pathname).toBe("/apps");
});

test("a link to another page with no changes does not ask", async () => {
  const user = userEvent.setup();
  const { router } = renderRoute("/settings");
  await screen.findByLabelText("LLM model");

  await user.click(within(screen.getByRole("navigation", { name: "Main" })).getByRole("link", { name: "Apps" }));

  expect(router.state.location.pathname).toBe("/apps");
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
});

test("a reload or a tab close with unsaved changes opens the dialog of the browser", async () => {
  const user = userEvent.setup();
  renderRoute("/settings");
  const unload = () => {
    const event = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(event);
    return event.defaultPrevented;
  };
  await screen.findByLabelText("LLM model");
  expect(unload()).toBe(false);

  await user.type(screen.getByLabelText("LLM model"), "qwen");

  expect(unload()).toBe(true);
});

test("Test connection stays disabled until LLM URL and model are set, then calls the probe API", async () => {
  let body: unknown;
  server.use(
    http.post("*/api/settings/llm/test", async ({ request }) => {
      body = await request.json();
      return HttpResponse.json({ latency_ms: 120 });
    }),
  );
  const user = userEvent.setup();
  renderRoute("/settings");
  const button = await screen.findByRole("button", { name: "Test connection" });

  expect(button).toBeDisabled();
  await user.type(screen.getByLabelText("LLM URL"), "http://ollama:11434");
  expect(button).toBeDisabled();
  await user.type(screen.getByLabelText("LLM model"), "qwen3:4b");
  expect(button).toBeEnabled();

  await user.click(button);

  expect(await screen.findByText("LLM connection works (120 ms).")).toBeInTheDocument();
  expect(body).toEqual({ llm_url: "http://ollama:11434", llm_model: "qwen3:4b" });

  await user.type(screen.getByLabelText("LLM model"), "-x");
  expect(screen.queryByText("LLM connection works (120 ms).")).not.toBeInTheDocument();
});

test("Test connection shows backend errors on failure", async () => {
  server.use(
    http.post("*/api/settings/llm/test", () =>
      HttpResponse.json({ error: "Bad Gateway", detail: "Cannot connect to the LLM server." }, { status: 502 }),
    ),
  );
  const user = userEvent.setup();
  renderRoute("/settings");
  await user.type(await screen.findByLabelText("LLM URL"), "http://ollama:11434");
  await user.type(screen.getByLabelText("LLM model"), "qwen3:4b");

  await user.click(screen.getByRole("button", { name: "Test connection" }));

  expect(await screen.findByRole("alert")).toHaveTextContent("Cannot connect to the LLM server.");
});

test("the health checks section has the uptime check, crash alert and restart loop defaults", async () => {
  let body: unknown;
  server.use(
    http.put("*/api/settings", async ({ request }) => {
      body = await request.json();
      return HttpResponse.json(settingsOut());
    }),
  );
  const user = userEvent.setup();
  renderRoute("/settings");
  const health = within(await screen.findByRole("region", { name: "Health check defaults" }));

  const interval = health.getByLabelText("Uptime check: interval");
  expect(within(interval).getAllByRole("option").map((option) => option.textContent)).toEqual([
    "30 min",
    "1 h",
    "6 h",
    "12 h",
    "24 h",
  ]);
  expect(interval).toHaveDisplayValue("6 h");
  expect(health.getByLabelText("Uptime check: failures before alert")).toHaveValue("3");
  expect(health.getByLabelText("Crash alert")).toHaveDisplayValue("On");
  expect(health.getByLabelText("Crash alert: wait (minutes)")).toHaveValue("5");
  expect(health.getByLabelText("Restart loop: restarts")).toHaveValue("3");
  expect(health.getByLabelText("Restart loop: window (minutes)")).toHaveValue("10");

  await user.selectOptions(interval, "1 h");
  await user.selectOptions(health.getByLabelText("Crash alert"), "Off");
  await user.click(screen.getByRole("button", { name: "Save" }));

  expect(await screen.findByText("Saved.")).toBeInTheDocument();
  expect(body).toMatchObject({ uptime_interval_minutes: "60", crash_alert: "false" });
});

test("on a phone, the sticky Save bar stays above the bottom tab bar", async () => {
  renderRoute("/settings");
  const save = await screen.findByRole("button", { name: "Save" });

  expect(save.closest(".sticky")).toHaveClass("max-md:bottom-tabbar");
});

test("the sections are closed at the first visit, and Expand all and Collapse all open and close them", async () => {
  localStorage.clear();
  const user = userEvent.setup();
  renderRoute("/settings");
  const alerts = await screen.findByRole("button", { name: /^Alerts/ });

  expect(alerts).toHaveAttribute("aria-expanded", "false");
  expect(screen.getByLabelText("System alerts")).not.toBeVisible();
  await user.click(screen.getByRole("button", { name: "Expand all" }));

  for (const name of ["Alerts", "Health check defaults", "Checks", "LLM", "Login and access", "Notifications", "Secrets and backup"]) {
    const header = within(screen.getByRole("region", { name })).getByRole("button", { name: new RegExp(`^${name}`) });
    expect(header).toHaveAttribute("aria-expanded", "true");
  }
  expect(screen.getByLabelText("System alerts")).toBeVisible();
  await user.click(screen.getByRole("button", { name: "Collapse all" }));

  expect(alerts).toHaveAttribute("aria-expanded", "false");
});

test("the browser remembers the open sections", async () => {
  localStorage.clear();
  const user = userEvent.setup();
  const first = renderRoute("/settings");
  await user.click(await screen.findByRole("button", { name: /^LLM/ }));
  first.unmount();

  renderRoute("/settings");

  expect(await screen.findByRole("button", { name: /^LLM/ })).toHaveAttribute("aria-expanded", "true");
  expect(screen.getByRole("button", { name: /^Alerts/ })).toHaveAttribute("aria-expanded", "false");
});

test("each section header shows a summary of its saved values", async () => {
  localStorage.clear();
  renderRoute("/settings");

  expect(await screen.findByRole("button", { name: /^Alerts/ })).toHaveTextContent("System: Medium · Traffic: Medium");
  expect(screen.getByRole("button", { name: /^Health check defaults/ })).toHaveTextContent("Uptime every 6 h · Crash alert on");
  expect(screen.getByRole("button", { name: /^Checks/ })).toHaveTextContent("Updates every 24 h · Metrics every 10 s");
  expect(screen.getByRole("button", { name: /^LLM/ })).toHaveTextContent("Not set");
  expect(screen.getByRole("button", { name: /^Secrets and backup/ })).toHaveTextContent("1 of 3 secrets set");
});

test("the (i) of a setting tells what it does, when and why to change it, and its default", async () => {
  const user = userEvent.setup();
  renderRoute("/settings");

  await user.click(await screen.findByRole("button", { name: "About Metrics interval (seconds)" }));

  const help = screen.getByRole("dialog", { name: "Metrics interval (seconds)" });
  expect(help).toHaveTextContent("What it does");
  expect(help).toHaveTextContent("When to change it");
  expect(help).toHaveTextContent("Why");
  expect(help).toHaveTextContent("Default: 10 s");
});

test("each setting and each part of the page has an (i)", async () => {
  renderRoute("/settings");
  await screen.findByLabelText("System alerts");

  for (const label of [
    "System alerts",
    "Traffic and log alerts",
    "Uptime check: interval",
    "Uptime check: failures before alert",
    "Crash alert",
    "Crash alert: wait (minutes)",
    "Restart loop: restarts",
    "Restart loop: window (minutes)",
    "Check interval (hours)",
    "Metrics interval (seconds)",
    "LLM URL",
    "LLM model",
    "LLM API key",
    "Passkeys",
    "MCP",
    "Devices",
    "GitHub token",
    "Push token",
    "Secret key",
    "Export and import",
  ]) {
    expect(await screen.findByRole("button", { name: `About ${label}` })).toBeInTheDocument();
  }
});

test("a closed section with a change says Unsaved, and the Save bar at the end of the page saves it", async () => {
  localStorage.clear();
  let body: unknown;
  server.use(
    http.put("*/api/settings", async ({ request }) => {
      body = await request.json();
      return HttpResponse.json(settingsOut());
    }),
  );
  const user = userEvent.setup();
  renderRoute("/settings");
  const checks = await screen.findByRole("button", { name: /^Checks/ });
  await user.click(checks);
  const interval = screen.getByLabelText("Check interval (hours)");
  await user.clear(interval);
  await user.type(interval, "12");
  await user.click(checks);

  expect(checks).toHaveTextContent("Unsaved");
  expect(screen.getByRole("button", { name: /^Alerts/ })).not.toHaveTextContent("Unsaved");
  // The bar is after the last section, so that it stays in view on all of the page.
  const save = screen.getByRole("button", { name: "Save" });
  const last = screen.getByRole("region", { name: "Secrets and backup" });
  expect(last.compareDocumentPosition(save) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  await user.click(save);

  expect(await screen.findByText("Saved.")).toBeInTheDocument();
  expect(body).toMatchObject({ check_interval_hours: "12" });
});

test("a save error opens the sections of the fields that are not correct", async () => {
  localStorage.clear();
  server.use(
    http.put("*/api/settings", () =>
      HttpResponse.json(
        { error: "Unprocessable Content", detail: [{ field: "check_interval_hours", message: "Give a number of 1 or more" }] },
        { status: 422 },
      ),
    ),
  );
  const user = userEvent.setup();
  renderRoute("/settings");
  const checks = await screen.findByRole("button", { name: /^Checks/ });
  await user.click(checks);
  await user.type(screen.getByLabelText("Check interval (hours)"), "0");
  await user.click(checks);

  await user.click(screen.getByRole("button", { name: "Save" }));

  expect(await screen.findByRole("alert")).toHaveTextContent("Check interval (hours): Give a number of 1 or more");
  expect(checks).toHaveAttribute("aria-expanded", "true");
  expect(screen.getByRole("button", { name: /^LLM/ })).toHaveAttribute("aria-expanded", "false");
});

test("a save with no answer from WT shows the error and opens no section", async () => {
  localStorage.clear();
  server.use(http.put("*/api/settings", () => HttpResponse.error()));
  const user = userEvent.setup();
  renderRoute("/settings");
  const checks = await screen.findByRole("button", { name: /^Checks/ });
  await user.click(checks);
  await user.type(screen.getByLabelText("Check interval (hours)"), "0");
  await user.click(checks);

  await user.click(screen.getByRole("button", { name: "Save" }));

  expect(await screen.findByRole("alert")).toBeInTheDocument();
  expect(checks).toHaveAttribute("aria-expanded", "false");
});

test("on a phone, the summary of a section header goes on its own line under the title", async () => {
  localStorage.clear();
  renderRoute("/settings");

  const summary = await screen.findByText("Uptime every 6 h · Crash alert on");

  expect(summary).toHaveClass("max-sm:basis-full");
  expect(summary).not.toHaveClass("truncate");
});

test("the page uses the full width of the main area, the same as the other pages", async () => {
  renderRoute("/settings");

  const title = await screen.findByRole("heading", { level: 1, name: "Settings" });
  const main = screen.getByRole("main");

  for (let box = title.parentElement; box !== null && box !== main; box = box.parentElement) {
    expect(box.className).not.toMatch(/max-w-/);
  }
});
