import { act, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { beforeEach, expect, test } from "vitest";

import { triggerUnauthorized } from "@/api/client";
import type { ContainerDetail, History } from "@/api/types";
import { formatEventTime } from "@/lib/time";
import { openContainerSections } from "@/test/containerSections";
import { containerDetail, history } from "@/test/fixtures";
import { gate } from "@/test/gate";
import { renderRoute } from "@/test/render";
import { server } from "@/test/server";

beforeEach(() => {
  openContainerSections();
});

function answer(detail: ContainerDetail) {
  server.use(http.get("*/api/containers/:name", () => HttpResponse.json(detail)));
}

test("the page shows the state, the health and the link to the logs", async () => {
  answer(containerDetail({ name: "web", state: "restarting", health: "unhealthy", health_label: "unhealthy" }));
  renderRoute("/containers/web");

  expect(await screen.findByRole("heading", { level: 1, name: "web" })).toBeInTheDocument();
  expect(await screen.findByText("restarting")).toHaveAttribute("data-variant", "warning");
  expect(screen.getByText("unhealthy")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Logs" })).toHaveAttribute("href", "/containers/web/logs");
});

test("the Health row has an (i) button that tells what the badges mean", async () => {
  answer(containerDetail({ name: "web" }));
  renderRoute("/containers/web");

  const health = (await screen.findByText("Health")).nextElementSibling as HTMLElement;
  expect(within(health).getByRole("button", { name: "What the health badges mean" })).toBeInTheDocument();
});

test("the page shows the events of the last 30 days, newest first", async () => {
  const unhealthy = new Date(Date.now() - 2 * 3600_000).toISOString();
  const recovered = new Date(Date.now() - 5 * 60_000).toISOString();
  answer(
    containerDetail({
      events: [
        { kind: "recovered_health", label: "Healthy again", time: recovered, impact_worse: false },
        { kind: "became_unhealthy", label: "Unhealthy", time: unhealthy, impact_worse: false },
      ],
    }),
  );
  renderRoute("/containers/web");

  const events = within(await screen.findByRole("region", { name: "Events (last 30 days)" }));
  const items = events.getAllByRole("listitem").map((item) => item.textContent);
  // The exact time shows too: a phone has no hover, and the admin needs the time to find the lines in the log.
  expect(items).toEqual([
    `${formatEventTime(recovered, Date.now())}: Healthy again`,
    `${formatEventTime(unhealthy, Date.now())}: Unhealthy`,
  ]);
});

test("the update and the events come first, and the settings last", async () => {
  answer(containerDetail({ name: "web" }));
  renderRoute("/containers/web");
  await screen.findByRole("region", { name: "Errors" });

  const titles = screen.getAllByRole("heading", { level: 2 }).map((heading) => heading.textContent);
  expect(titles.filter((title) => title !== "Traffic")).toEqual([
    "Update",
    "Events (last 30 days)",
    "Resources",
    "Errors",
    "Container settings",
  ]);
});

test("with no events, the page says so", async () => {
  answer(containerDetail());
  renderRoute("/containers/web");

  expect(await screen.findByText("No events in the last 30 days.")).toBeInTheDocument();
});

test("an unknown container shows the API error", async () => {
  server.use(
    http.get("*/api/containers/:name", () =>
      HttpResponse.json({ error: "Not Found", detail: "No container 'web'" }, { status: 404 }),
    ),
  );
  renderRoute("/containers/web");

  expect(await screen.findByRole("alert")).toHaveTextContent("No container 'web'");
});

test("no image and no tag show a dash", async () => {
  answer(containerDetail({ image: null, tag: null }));
  renderRoute("/containers/web");

  const image = (await screen.findByText("Image")).nextElementSibling;
  const running = screen.getByText("Running").nextElementSibling;
  expect(image).toHaveTextContent("-");
  expect(running).toHaveTextContent("-");
});

test("the breadcrumb links to the container list", async () => {
  answer(containerDetail({ name: "web" }));
  renderRoute("/containers/web");
  const crumbs = await screen.findByRole("navigation", { name: "Breadcrumb" });

  expect(within(crumbs).getByRole("link", { name: "Apps" })).toHaveAttribute("href", "/apps");
  expect(within(crumbs).getByText("web")).toHaveAttribute("aria-current", "page");
});

test("the Resources section shows the current values and the charts of the container", async () => {
  renderRoute("/containers/web");

  const resources = await screen.findByRole("region", { name: "Resources" });
  expect(await within(resources).findByText("9.1% (1.0 core)")).toBeInTheDocument();
  expect(within(resources).getByText("1.0 / 8.0 GiB")).toBeInTheDocument();
  expect(within(resources).getByText("In 1.2 KiB/s, out 300 B/s")).toBeInTheDocument();
  expect(within(resources).getByText("Read 0 B/s, write 4.0 KiB/s")).toBeInTheDocument();
  expect(await within(resources).findByRole("heading", { name: "CPU" })).toBeInTheDocument();
  expect(within(resources).getByRole("combobox", { name: "Range" })).toHaveValue("1h");
});

test("a container with no current values shows a dash and its history", async () => {
  renderRoute("/containers/db");

  const resources = await screen.findByRole("region", { name: "Resources" });
  expect(await within(resources).findByRole("heading", { name: "CPU" })).toBeInTheDocument();
  expect(within(resources).getAllByText("-")).toHaveLength(4);
});

test("the charts of a range with no values show the text of the API", async () => {
  server.use(
    http.get("*/api/metrics/containers/:name/history", () =>
      HttpResponse.json(history({ empty_label: "No values in this range." })),
    ),
  );
  renderRoute("/containers/web");

  const resources = await screen.findByRole("region", { name: "Resources" });
  expect(await within(resources).findByText("No values in this range.")).toBeInTheDocument();
});

test("the container page does not fetch sparklines", async () => {
  let sparklineFetches = 0;
  server.use(
    http.get("*/api/metrics/sparklines", () => {
      sparklineFetches++;
      return HttpResponse.json({ containers: {} });
    }),
  );
  renderRoute("/containers/web");

  const resources = await screen.findByRole("region", { name: "Resources" });
  expect(await within(resources).findByRole("heading", { name: "CPU" })).toBeInTheDocument();
  expect(sparklineFetches).toBe(0);
});

test("a switch to an other container never shows the charts of the old container", async () => {
  const user = userEvent.setup();
  const slow = gate();
  server.use(
    http.get("*/api/metrics/containers/:name/history", async ({ params, request }) => {
      const name = String(params.name);
      const range = new URL(request.url).searchParams.get("range") as History["range"];
      if (name === "db" && range === "24h") await slow.promise;
      const [cpu] = history().charts;
      if (!cpu) throw new Error("no chart");
      return HttpResponse.json(history({ range, charts: [{ ...cpu, title: `CPU of ${name}` }] }));
    }),
  );
  // db is in the cache with the 1h range. web then gets the 24h range.
  const { router } = renderRoute("/containers/db");
  expect(await screen.findByRole("heading", { name: "CPU of db" })).toBeInTheDocument();
  await act(() => router.navigate("/containers/web"));
  expect(await screen.findByRole("heading", { name: "CPU of web" })).toBeInTheDocument();
  await user.selectOptions(screen.getByRole("combobox", { name: "Range" }), "24 hours");

  await act(() => router.navigate("/containers/db"));

  expect(await screen.findByRole("heading", { level: 1, name: "db" })).toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: "CPU of web" })).not.toBeInTheDocument();
  slow.release();
  expect(await screen.findByRole("heading", { name: "CPU of db" })).toBeInTheDocument();
});

test("a switch to an other container closes the release source form", async () => {
  const user = userEvent.setup();
  server.use(
    http.get("*/api/containers/:name", ({ params }) =>
      HttpResponse.json(containerDetail({ name: String(params.name), release_source: `owner/${String(params.name)}` })),
    ),
  );
  // db is in the cache. The form of web must not stay open on db.
  const { router } = renderRoute("/containers/db");
  expect(await screen.findByRole("heading", { level: 1, name: "db" })).toBeInTheDocument();
  await act(() => router.navigate("/containers/web"));
  const web = within(await screen.findByRole("region", { name: "Release source" }));
  await user.click(web.getByRole("button", { name: "Edit" }));
  expect(web.getByRole("textbox", { name: "GitHub or Docker Hub URL" })).toHaveValue("owner/web");

  await act(() => router.navigate("/containers/db"));

  expect(await screen.findByRole("heading", { level: 1, name: "db" })).toBeInTheDocument();
  const db = within(screen.getByRole("region", { name: "Release source" }));
  expect(db.queryByRole("textbox")).not.toBeInTheDocument();
  expect(db.getByText("owner/db")).toBeInTheDocument();
});

test("an update event shows its result, in red when the update made the app worse", async () => {
  const time = new Date(Date.now() - 3 * 3600_000).toISOString();
  answer(
    containerDetail({
      events: [
        {
          kind: "version_changed",
          label: "New version 1.8.2 → 1.9.0",
          time,
          impact_label: "Errors 0.2% → 4.1%",
          impact_worse: true,
        },
        { kind: "version_changed", label: "New version 1.8.1 → 1.8.2", time, impact_label: "Errors 0.2% → 0.2%", impact_worse: false },
      ],
    }),
  );
  renderRoute("/containers/web");

  const events = within(await screen.findByRole("region", { name: "Events (last 30 days)" }));
  expect(events.getAllByRole("listitem").map((item) => item.textContent)).toEqual([
    `${formatEventTime(time, Date.now())}: New version 1.8.2 → 1.9.0 · Errors 0.2% → 4.1%`,
    `${formatEventTime(time, Date.now())}: New version 1.8.1 → 1.8.2 · Errors 0.2% → 0.2%`,
  ]);
  expect(events.getByText("Errors 0.2% → 4.1%")).toHaveClass("text-destructive");
  expect(events.getByText("Errors 0.2% → 0.2%")).not.toHaveClass("text-destructive");
});

test("the Traffic section shows the charts of the API, and does not show with no requests", async () => {
  const requests = {
    key: "requests",
    title: "Requests",
    unit: "per_minute" as const,
    max: null,
    series: [{ key: "2xx", label: "2xx", values: [10, 12] }],
    stacked: true,
    note: null,
  };
  server.use(http.get("*/api/metrics/containers/:name/traffic", () => HttpResponse.json(history({ charts: [requests] }))));
  renderRoute("/containers/web");

  const traffic = await screen.findByRole("region", { name: "Traffic" });
  expect(await within(traffic).findByRole("heading", { name: "Requests" })).toBeInTheDocument();
});

test("with no requests the page has no Traffic section", async () => {
  renderRoute("/containers/web");

  await screen.findByRole("region", { name: "Errors" });
  expect(screen.queryByRole("region", { name: "Traffic" })).not.toBeInTheDocument();
});

test("the Errors section shows the top error types with a link to their lines", async () => {
  const lastSeen = new Date(Date.now() - 10 * 60_000).toISOString();
  const firstSeen = new Date(Date.now() - 3 * 3600_000).toISOString();
  const top = [
    {
      text: "db timeout after <*> ms",
      source: "log" as const,
      count: 42,
      first_seen: firstSeen,
      last_seen: lastSeen,
      new: true,
      logs_path: "/containers/web/logs?since=a&until=b",
    },
    {
      text: "GET /api/assets/<*> → 502",
      source: "request" as const,
      count: 3,
      first_seen: firstSeen,
      last_seen: lastSeen,
      new: false,
      logs_path: "/containers/web/logs?since=c&until=d",
    },
  ];
  server.use(http.get("*/api/metrics/containers/:name/errors", () => HttpResponse.json({ history: history(), top })));
  renderRoute("/containers/web");

  const errors = await screen.findByRole("region", { name: "Errors" });
  const table = await within(errors).findByRole("table", { name: "Top errors" });
  const [head, firstRow, secondRow] = within(table).getAllByRole("row");
  if (!head || !firstRow || !secondRow) throw new Error("no rows");
  expect(within(head).getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual([
    "Error",
    "Count",
    "First seen",
    "Last seen",
    "Lines",
  ]);
  const first = within(firstRow);
  expect(first.getByText("db timeout after <*> ms")).toBeInTheDocument();
  expect(first.getByText("new")).toBeInTheDocument();
  expect(first.getByText("42")).toBeInTheDocument();
  expect(first.getByText("10 minutes ago")).toBeInTheDocument();
  expect(first.getByRole("link", { name: "Show lines" })).toHaveAttribute("href", "/containers/web/logs?since=a&until=b");
  const second = within(secondRow);
  expect(second.getByText("Failed request")).toBeInTheDocument();
  expect(second.queryByText("new")).not.toBeInTheDocument();
  // The chart of the error lines.
  expect(within(errors).getByRole("heading", { name: "CPU" })).toBeInTheDocument();
});

test("with no error types the Errors section says so", async () => {
  renderRoute("/containers/web");

  const errors = await screen.findByRole("region", { name: "Errors" });
  expect(await within(errors).findByText("No errors in this range.")).toBeInTheDocument();
});

/** Open the page of "web" and change one form. */
async function openWithChange(form: string) {
  const user = userEvent.setup();
  answer(containerDetail({ name: "web" }));
  const { router } = renderRoute("/containers/web");
  const section = within(await screen.findByRole("region", { name: form }));
  if (form === "Release source") await user.click(section.getByRole("button", { name: "Edit" }));
  const [input] = section.getAllByRole("textbox");
  if (!input) throw new Error("No input");
  await user.type(input, "5");
  return { user, router };
}

const settingsLink = () => within(screen.getByRole("navigation", { name: "Main" })).getByRole("link", { name: "Settings" });

test.each(["Health checks", "Traffic alerts", "Log alerts", "Release source"])(
  "a link to another page with unsaved changes in %s asks first",
  async (form) => {
    const { user, router } = await openWithChange(form);

    await user.click(settingsLink());
    const dialog = await screen.findByRole("alertdialog", { name: "Leave without saving?" });
    await user.click(within(dialog).getByRole("button", { name: "Stay" }));
    expect(router.state.location.pathname).toBe("/containers/web");

    await user.click(settingsLink());
    await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Leave" }));
    expect(router.state.location.pathname).toBe("/settings");
  },
);

test.each([
  ["Health checks", "Discard"],
  ["Traffic alerts", "Discard"],
  ["Log alerts", "Discard"],
  ["Release source", "Cancel"],
])("after the changes in %s go, a link does not ask", async (form, button) => {
  const { user, router } = await openWithChange(form);
  await user.click(screen.getByRole("button", { name: button }));

  await user.click(settingsLink());

  expect(router.state.location.pathname).toBe("/settings");
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
});

test("the end of the session opens the login page, also with unsaved changes", async () => {
  const { router } = await openWithChange("Health checks");
  server.use(
    http.get("*/api/auth/state", () =>
      HttpResponse.json({
        setup_required: false,
        logged_in: false,
        has_passkeys: false,
        idle_timeout_seconds: 300,
        expires_at: null,
      }),
    ),
  );

  act(() => {
    triggerUnauthorized();
  });

  expect(await screen.findByRole("heading", { level: 1, name: "Log in" })).toBeInTheDocument();
  expect(router.state.location.pathname).toBe("/login");
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
});
