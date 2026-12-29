import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { beforeEach, expect, test } from "vitest";

import type { ContainerDetail } from "@/api/types";
import { alertConfig, containerDetail, healthConfig } from "@/test/fixtures";
import { renderRoute } from "@/test/render";
import { server } from "@/test/server";

const TITLES = ["Health checks", "Traffic alerts", "Log alerts", "Release source"];

let calls: string[] = [];

// A fake backend. `alertError`: the API refuses the alert settings.
function start({ detail = {}, alertError = false }: { detail?: Partial<ContainerDetail>; alertError?: boolean } = {}) {
  let current = containerDetail(detail);
  server.use(
    http.get("*/api/containers/:name", () => HttpResponse.json(current)),
    http.put("*/api/containers/:name/health-config", async ({ request }) => {
      calls.push("health");
      const body = (await request.json()) as Record<string, string>;
      const saved = healthConfig({
        uptime_failures: body.uptime_failures ? Number(body.uptime_failures) : null,
        summary: "Saved health",
      });
      current = { ...current, health_config: saved };
      return HttpResponse.json(saved);
    }),
    http.put("*/api/containers/:name/alert-config", async ({ request }) => {
      calls.push("alerts");
      if (alertError) {
        return HttpResponse.json(
          { error: "Unprocessable Entity", detail: [{ field: "alert_error_lines", message: "Too small" }] },
          { status: 422 },
        );
      }
      const body = (await request.json()) as Record<string, string>;
      const saved = alertConfig({ alert_error_lines: body.alert_error_lines ? Number(body.alert_error_lines) : null });
      current = { ...current, alert_config: saved };
      return HttpResponse.json(saved);
    }),
  );
  const user = userEvent.setup();
  renderRoute("/containers/web");
  return user;
}

const header = (title: string) => screen.findByRole("button", { name: new RegExp(`^${title}`) });

beforeEach(() => {
  calls = [];
});

test("the sections start closed, with a summary in each header, and there is no Save bar", async () => {
  start();

  const summaries = [
    "No uptime check · Crash alert on",
    "Errors on · Slow on · Logins on",
    "Error lines on",
    "nginx/nginx · confirmed",
  ];
  for (const [index, title] of TITLES.entries()) {
    const button = await header(title);
    expect(button).toHaveAttribute("aria-expanded", "false");
    expect(button).toHaveTextContent(summaries[index] ?? "");
    expect(screen.getByRole("heading", { level: 3, name: new RegExp(`^${title}`) })).toBeInTheDocument();
  }
  expect(screen.queryByRole("button", { name: "Save" })).not.toBeInTheDocument();
});

test("each section has its own inputs", async () => {
  const user = start();
  await user.click(await screen.findByRole("button", { name: "Expand all" }));

  const labels = (title: string) =>
    within(screen.getByRole("region", { name: title }))
      .queryAllByRole("button", { name: /^About/ })
      .map((button) => button.getAttribute("aria-label"));
  expect(labels("Health checks")).toHaveLength(5);
  expect(labels("Traffic alerts")).toHaveLength(7);
  expect(labels("Log alerts")).toEqual(["About Error lines alert", "About Error lines: limit in 10 min"]);

  await user.click(screen.getByRole("button", { name: "Collapse all" }));
  for (const title of TITLES) expect(await header(title)).toHaveAttribute("aria-expanded", "false");
});

test("the browser keeps an open section for the next visit", async () => {
  const user = start();
  await user.click(await header("Log alerts"));

  expect(localStorage.getItem("wt.containerOpen")).toBe('["logs"]');
});

test("one Save saves the changes of all sections, then the bar says Saved", async () => {
  const user = start();
  await user.click(await screen.findByRole("button", { name: "Expand all" }));
  await user.type(screen.getByLabelText("Uptime check: failures before alert"), "2");
  await user.type(screen.getByLabelText("Error lines: limit in 10 min"), "30");
  await user.click(await header("Health checks"));

  expect(await header("Health checks")).toHaveTextContent("Unsaved");
  expect(await header("Log alerts")).toHaveTextContent("Unsaved");
  expect(await header("Traffic alerts")).not.toHaveTextContent("Unsaved");
  await user.click(screen.getByRole("button", { name: "Save" }));

  expect(await screen.findByText("Saved.")).toBeInTheDocument();
  expect(calls).toEqual(["health", "alerts"]);
  expect(await header("Health checks")).toHaveTextContent("Saved health");
  expect(await header("Health checks")).not.toHaveTextContent("Unsaved");
  expect(screen.getByLabelText("Error lines: limit in 10 min")).toHaveValue("30");
});

test("Save sends only the part with changes", async () => {
  const user = start();
  await user.click(await header("Log alerts"));
  await user.type(screen.getByLabelText("Error lines: limit in 10 min"), "30");
  await user.click(screen.getByRole("button", { name: "Save" }));

  expect(await screen.findByText("Saved.")).toBeInTheDocument();
  expect(calls).toEqual(["alerts"]);
});

test("an error opens the closed section of the wrong field, and the other part stays saved", async () => {
  const user = start({ alertError: true });
  await user.click(await screen.findByRole("button", { name: "Expand all" }));
  await user.type(screen.getByLabelText("Uptime check: failures before alert"), "2");
  await user.type(screen.getByLabelText("Error lines: limit in 10 min"), "0");
  await user.click(screen.getByRole("button", { name: "Collapse all" }));
  await user.click(screen.getByRole("button", { name: "Save" }));

  expect(await screen.findByText(/Error lines: limit in 10 min: Too small/)).toBeInTheDocument();
  expect(await header("Log alerts")).toHaveAttribute("aria-expanded", "true");
  expect(await header("Health checks")).toHaveAttribute("aria-expanded", "false");
  await waitFor(async () => {
    expect(await header("Health checks")).not.toHaveTextContent("Unsaved");
  });
  expect(await header("Log alerts")).toHaveTextContent("Unsaved");
  expect(screen.getByLabelText("Error lines: limit in 10 min")).toHaveValue("0");
});

test("a server error with no fields opens no section", async () => {
  const user = start();
  server.use(http.put("*/api/containers/:name/alert-config", () => HttpResponse.error()));
  await user.click(await header("Log alerts"));
  await user.type(screen.getByLabelText("Error lines: limit in 10 min"), "30");
  await user.click(await header("Log alerts"));
  await user.click(screen.getByRole("button", { name: "Save" }));

  expect(await screen.findByRole("alert")).toBeInTheDocument();
  expect(await header("Log alerts")).toHaveAttribute("aria-expanded", "false");
});

test("Discard puts back the saved values and hides the bar", async () => {
  const user = start();
  await user.click(await header("Log alerts"));
  await user.type(screen.getByLabelText("Error lines: limit in 10 min"), "30");
  await user.click(screen.getByRole("button", { name: "Discard" }));

  expect(screen.getByLabelText("Error lines: limit in 10 min")).toHaveValue("");
  expect(screen.queryByRole("button", { name: "Save" })).not.toBeInTheDocument();
});

test("the link to add a release source opens its section", async () => {
  const user = start({
    detail: { status: "no source", release_source: null, source_confirmed: true, source_summary: "Not set" },
  });
  await user.click(await screen.findByRole("link", { name: "Add a release source" }));

  expect(await header("Release source")).toHaveAttribute("aria-expanded", "true");
});
