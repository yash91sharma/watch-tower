import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { delay, http, HttpResponse } from "msw";
import { expect, test, vi } from "vitest";

import type { Group } from "@/api/types";
import { container } from "@/test/fixtures";
import { renderRoute } from "@/test/render";
import { server } from "@/test/server";

function answer(groups: Group[]) {
  server.use(http.get("*/api/containers", () => HttpResponse.json(groups)));
}

test("groups show in API order with their containers", async () => {
  answer([
    { project: "media", label: "media", update: "none", containers: [container({ name: "plex" }), container({ name: "sonarr" })] },
    { project: null, label: "Other", update: "none", containers: [container({ name: "adhoc" })] },
  ]);
  renderRoute("/apps");

  const groups = await screen.findAllByRole("region");
  expect(groups.map((group) => within(group).getByRole("heading").textContent)).toEqual(["media", "Other"]);
  const media = screen.getByRole("region", { name: "media" });
  const names = within(media)
    .getAllByRole("link")
    .filter((link) => !link.hasAttribute("target") && !link.getAttribute("href")?.endsWith("/logs"));
  expect(names.map((link) => link.textContent)).toEqual(["plex", "sonarr"]);
  expect(within(media).getByRole("link", { name: "plex" })).toHaveAttribute("href", "/containers/plex");
});

test("a closed group shows the number of its unhealthy and exited containers and its updates", async () => {
  const user = userEvent.setup();
  const plex = container({ name: "plex", health: "unhealthy", health_label: "unhealthy" });
  answer([
    {
      project: "media",
      label: "media",
      update: "critical",
      update_label: "1 critical update",
      unhealthy_label: "1 unhealthy",
      exited_label: "1 exited",
      containers: [plex],
    },
  ]);
  renderRoute("/apps");

  await user.click(await screen.findByRole("button", { name: "media" }));

  expect(screen.getByText("1 unhealthy")).toBeVisible();
  expect(screen.getByText("1 exited")).toBeVisible();
  expect(screen.getByText("1 critical update")).toBeVisible();
});

test("a click on the group name collapses and expands the group", async () => {
  const user = userEvent.setup();
  answer([{ project: "media", label: "media", update: "none", containers: [container({ name: "plex" }), container({ name: "sonarr" })] }]);
  renderRoute("/apps");

  const toggle = await screen.findByRole("button", { name: "media" });
  expect(toggle).toHaveAttribute("aria-expanded", "true");
  expect(screen.getByText("2 containers")).toBeInTheDocument();

  await user.click(toggle);
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  expect(screen.queryByRole("link", { name: "plex" })).not.toBeInTheDocument();
  expect(screen.getByText("2 containers")).toBeInTheDocument();

  await user.click(toggle);
  expect(toggle).toHaveAttribute("aria-expanded", "true");
  expect(screen.getByRole("link", { name: "plex" })).toBeInTheDocument();
});

test("a collapsed group stays collapsed when the page opens again", async () => {
  const user = userEvent.setup();
  answer([
    { project: "media", label: "media", update: "none", containers: [container({ name: "plex" })] },
    { project: null, label: "Other", update: "none", containers: [container({ name: "adhoc" })] },
  ]);
  const first = renderRoute("/apps");
  await user.click(await screen.findByRole("button", { name: "media" }));
  first.unmount();

  renderRoute("/apps");

  expect(await screen.findByRole("button", { name: "media" })).toHaveAttribute("aria-expanded", "false");
  expect(screen.getByRole("button", { name: "Other" })).toHaveAttribute("aria-expanded", "true");
  expect(screen.queryByRole("link", { name: "plex" })).not.toBeInTheDocument();
  expect(within(screen.getByRole("region", { name: "media" })).getByText("1 container")).toBeInTheDocument();
});

test("a row shows the container fields", async () => {
  answer([
    {
      project: "web",
      label: "web",
      update: "none",
      containers: [
        container({
          name: "app",
          state: "running",
          health: "unhealthy",
          health_label: "unhealthy",
          tag: "2.1.0",
          latest_version: "2.3.0",
          status: "update",
          status_label: "critical update",
          severity: "critical",
        }),
      ],
    },
  ]);
  renderRoute("/apps");

  const row = (await screen.findByRole("link", { name: "app" })).closest("tr");
  if (!row) throw new Error("No row");
  const cells = within(row).getAllByRole("cell").map((cell) => cell.textContent);
  // The overview has no values for "app": CPU and memory show "-". No traffic: "-".
  // The running and the latest version are in one column. One badge shows the update and its severity.
  expect(cells).toEqual(["app", "running", "unhealthy", "-", "-", "-", "2.1.0 → 2.3.0", "critical update"]);
  expect(within(row).getByText("critical update")).toHaveAttribute("data-variant", "destructive");
  expect(within(row).getByText("running")).toHaveAttribute("data-variant", "success");
  expect(within(row).getByRole("link", { name: "2.3.0" })).toHaveAttribute(
    "href",
    "https://github.com/nginx/nginx/releases/tag/1.27.0",
  );
});

test("a container with no update shows only its running version", async () => {
  answer([{ project: "web", label: "web", update: "none", containers: [container({ name: "app", tag: "1.27.0" })] }]);
  renderRoute("/apps");

  const row = (await screen.findByRole("link", { name: "app" })).closest("tr");
  if (!row) throw new Error("No row");
  expect(within(row).getAllByRole("cell")[6]).toHaveTextContent(/^1\.27\.0$/);
});

test("the row shows the labels from the API, and empty values show a dash", async () => {
  answer([
    {
      project: null,
      label: "Other",
      update: "none",
      containers: [container({
          name: "db",
          health: "none",
          health_label: "no healthcheck",
          tag: null,
          latest_version: null,
          latest_url: null,
          status: "no check",
          status_label: "no check",
        }),
      ],
    },
  ]);
  renderRoute("/apps");

  const row = (await screen.findByRole("link", { name: "db" })).closest("tr");
  if (!row) throw new Error("No row");
  const cells = within(row).getAllByRole("cell").map((cell) => cell.textContent);
  expect(cells).toEqual(["db", "running", "no healthcheck", "-", "-", "-", "-", "no check"]);
});

test("the page shows a loading text", async () => {
  server.use(
    http.get("*/api/containers", async () => {
      await delay(50);
      return HttpResponse.json([]);
    }),
  );
  renderRoute("/apps");

  expect(await screen.findByText("Loading containers…")).toBeInTheDocument();
  expect(await screen.findByText(/No containers/)).toBeInTheDocument();
});

test("no containers shows the empty state", async () => {
  answer([]);
  renderRoute("/apps");

  expect(await screen.findByText(/No containers/)).toBeInTheDocument();
});

test("an API error shows the error", async () => {
  server.use(
    http.get("*/api/containers", () =>
      HttpResponse.json({ error: "Internal Server Error", detail: "An error occurred. See the WT log." }, { status: 500 }),
    ),
  );
  renderRoute("/apps");

  expect(await screen.findByRole("alert")).toHaveTextContent("An error occurred. See the WT log.");
});

test("the table has clear column names", async () => {
  answer([{ project: "web", label: "web", update: "none", containers: [container({ name: "app" })] }]);
  renderRoute("/apps");

  const region = await screen.findByRole("region", { name: "web" });
  expect(within(region).getAllByRole("columnheader").map((head) => head.textContent)).toEqual([
    "Name",
    "State",
    "Health",
    "CPU",
    "Memory",
    "Traffic",
    "Version",
    "Update",
  ]);
});

test("the Health column header has an (i) button that tells what the badges mean", async () => {
  answer([{ project: "web", label: "web", update: "none", containers: [container({ name: "app" })] }]);
  renderRoute("/apps");

  const region = await screen.findByRole("region", { name: "web" });
  const health = within(region).getByRole("columnheader", { name: /Health/ });
  expect(within(health).getByRole("button", { name: "What the health badges mean" })).toBeInTheDocument();
});

test("on a phone, a row is a grid with all values and the update status is in its first line", async () => {
  answer([{ project: "web", label: "web", update: "none", containers: [container({ name: "app" })] }]);
  renderRoute("/apps");

  const region = await screen.findByRole("region", { name: "web" });
  // jsdom has no CSS: the test checks the classes. No value is hidden on a phone.
  const cells = within(region).getAllByRole("cell");
  expect(cells).toHaveLength(8);
  expect(cells.some((cell) => cell.className.includes("max-sm:hidden"))).toBe(false);
  expect(cells[0]?.parentElement).toHaveClass("max-sm:grid");
  expect(cells[0]).toHaveClass("max-sm:row-start-1");
  expect(cells[7]).toHaveClass("max-sm:row-start-1");
  // The header is only for screen readers, so its (i) button must not get the focus.
  expect(within(region).getByRole("table").querySelector("thead")).toHaveClass("max-sm:sr-only");
  expect(within(region).getByRole("button", { name: "What the health badges mean" }).parentElement).toHaveClass("max-sm:hidden");
  // A long name wraps, and the group header wraps (the count stays in the box).
  const name = within(region).getByRole("link", { name: "app" });
  expect(name).toHaveClass("max-sm:break-all");
  expect(name.closest("td")).toHaveClass("max-sm:whitespace-normal");
  expect(within(region).getByRole("heading", { name: "web" }).parentElement).toHaveClass("flex-wrap");
});

test("on a tablet, the table scrolls to the side with the name in view", async () => {
  answer([{ project: "web", label: "web", update: "none", containers: [container({ name: "app" })] }]);
  renderRoute("/apps");

  const region = await screen.findByRole("region", { name: "web" });
  expect(within(region).getByRole("table").parentElement).toHaveClass("overflow-x-auto");
  expect(within(region).getAllByRole("columnheader")[0]).toHaveClass("sm:sticky", "sm:left-0");
  expect(within(region).getAllByRole("cell")[0]).toHaveClass("sm:sticky", "sm:left-0");
});

test("every second row has a stripe color", async () => {
  answer([
    {
      project: "web",
      label: "web",
      update: "none",
      containers: [container({ name: "a" }), container({ name: "b" }), container({ name: "c" })],
    },
  ]);
  renderRoute("/apps");

  const rows = await Promise.all(["a", "b", "c"].map(async (name) => (await screen.findByRole("link", { name })).closest("tr")));
  expect(rows.map((row) => row?.classList.contains("even:bg-muted/30"))).toEqual([true, true, true]);
});

test("the group header color shows the update level of the group", async () => {
  answer([
    { project: "a", label: "a", update: "critical", containers: [container({ name: "a1" })] },
    { project: "b", label: "b", update: "update", containers: [container({ name: "b1" })] },
    { project: "c", label: "c", update: "none", containers: [container({ name: "c1" })] },
  ]);
  renderRoute("/apps");

  const header = (label: string) => screen.getByRole("heading", { name: label }).parentElement;
  await screen.findByRole("heading", { name: "a" });
  expect(header("a")).toHaveClass("bg-group-critical");
  expect(header("b")).toHaveClass("bg-group-update");
  expect(header("c")).toHaveClass("bg-group-ok");
});

test("the latest version links to its GitHub release in a new tab", async () => {
  answer([
    {
      project: "web",
      label: "web",
      update: "none",
      containers: [container({ name: "a" }), container({ name: "b", latest_version: null, latest_url: null })],
    },
  ]);
  renderRoute("/apps");

  const link = await screen.findByRole("link", { name: "1.27.0" });
  expect(link).toHaveAttribute("href", "https://github.com/nginx/nginx/releases/tag/1.27.0");
  expect(link).toHaveAttribute("target", "_blank");
  expect(link).toHaveAttribute("rel", "noreferrer");
  expect(screen.getAllByRole("link", { name: "1.27.0" })).toHaveLength(1);
});

test("the table links always have an underline, and the release link has an external-link icon", async () => {
  answer([{ project: "web", label: "web", update: "none", containers: [container({ name: "a" })] }]);
  renderRoute("/apps");

  const release = await screen.findByRole("link", { name: "1.27.0" });
  expect(release).toHaveClass("underline");
  expect(release.querySelector("svg")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "a" })).toHaveClass("underline");
});

test("a row shows the CPU and memory of the container with a sparkline", async () => {
  answer([{ project: "site", label: "site", update: "none", containers: [container({ name: "web" })] }]);
  renderRoute("/apps");

  const site = await screen.findByRole("region", { name: "site" });
  // App details shows only the used memory (a narrow column).
  const row = (await within(site).findByText("1.0 GiB")).closest("tr");
  if (!row) throw new Error("no row");
  expect(within(row).getByText("9.1% (1.0 core)")).toBeInTheDocument();
  expect(await within(row).findByRole("img", { name: "CPU of web, last hour" })).toBeInTheDocument();
  expect(within(row).getByRole("img", { name: "Memory of web, last hour" })).toBeInTheDocument();
});

test("the name cell has a Logs link", async () => {
  answer([{ project: "site", label: "site", update: "none", containers: [container({ name: "web" })] }]);
  renderRoute("/apps");

  expect(await screen.findByRole("link", { name: "Logs of web" })).toHaveAttribute("href", "/containers/web/logs");
});

test("the group header shows the sums of the group", async () => {
  answer([{ project: "site", label: "site", update: "none", containers: [container({ name: "web" })] }]);
  renderRoute("/apps");

  const site = await screen.findByRole("region", { name: "site" });
  expect(await within(site).findByText("CPU 9.1% (1.0 core)")).toBeInTheDocument();
  expect(within(site).getByText("Memory 1.0 GiB")).toBeInTheDocument();
});

test("?group= opens that group and scrolls to it", async () => {
  const scroll = vi.fn();
  Element.prototype.scrollIntoView = scroll;
  localStorage.setItem("wt.collapsedGroups", JSON.stringify(["media", "Other"]));
  answer([
    { project: "media", label: "media", update: "none", containers: [container({ name: "plex" })] },
    { project: null, label: "Other", update: "none", containers: [container({ name: "adhoc" })] },
  ]);
  renderRoute("/apps?group=media");

  expect(await screen.findByRole("button", { name: "media" })).toHaveAttribute("aria-expanded", "true");
  expect(screen.getByRole("button", { name: "Other" })).toHaveAttribute("aria-expanded", "false");
  expect(scroll).toHaveBeenCalledTimes(1);
});

test("Collapse all and Expand all change all groups, and the change stays", async () => {
  const user = userEvent.setup();
  answer([
    { project: "media", label: "media", update: "none", containers: [container({ name: "plex" })] },
    { project: null, label: "Other", update: "none", containers: [container({ name: "adhoc" })] },
  ]);
  const first = renderRoute("/apps");

  await user.click(await screen.findByRole("button", { name: "Collapse all" }));
  expect(screen.getByRole("button", { name: "media" })).toHaveAttribute("aria-expanded", "false");
  expect(screen.getByRole("button", { name: "Other" })).toHaveAttribute("aria-expanded", "false");
  first.unmount();

  renderRoute("/apps");
  expect(await screen.findByRole("button", { name: "media" })).toHaveAttribute("aria-expanded", "false");
  expect(screen.getByRole("button", { name: "Other" })).toHaveAttribute("aria-expanded", "false");

  await user.click(screen.getByRole("button", { name: "Expand all" }));
  expect(screen.getByRole("button", { name: "media" })).toHaveAttribute("aria-expanded", "true");
  expect(screen.getByRole("button", { name: "Other" })).toHaveAttribute("aria-expanded", "true");
  expect(screen.getByRole("link", { name: "plex" })).toBeInTheDocument();
});

test("with no containers, the page has no Collapse all and Expand all buttons", async () => {
  answer([]);
  renderRoute("/apps");

  expect(await screen.findByText(/no containers/i)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Collapse all" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Expand all" })).not.toBeInTheDocument();
});

test("the Check now button of an app is in the open group body, not in the header", async () => {
  answer([{ project: "web", label: "web", update: "none", containers: [container({ name: "app" })] }]);
  renderRoute("/apps");

  const region = await screen.findByRole("region", { name: "web" });
  const button = await within(region).findByRole("button", { name: "Check now: web" });
  const header = within(region).getByRole("heading", { name: "web" }).parentElement;
  expect(header).not.toContainElement(button);
  expect(within(region).getByRole("table").closest("[id$='-body']")).toContainElement(button);
});

test("on a touch screen, the group header is tall enough to tap and shows the tap", async () => {
  answer([{ project: "web", label: "web", update: "none", containers: [container({ name: "app" })] }]);
  renderRoute("/apps");

  const toggle = await screen.findByRole("button", { name: "web" });
  expect(toggle).toHaveClass("pointer-coarse:py-3", "active:bg-muted");
});

test("the Traffic cell shows the requests of the last hour, a red dot for an open alert, and a dash with no traffic", async () => {
  const requests = [...Array<null>(59).fill(null), 12];
  answer([
    {
      project: "site",
      label: "site",
      update: "none",
      containers: [
        container({ name: "web", traffic: { label: "12/min · 0.4%", short_label: "12/min", alert: true, requests } }),
        container({ name: "db", traffic: null }),
      ],
    },
  ]);
  renderRoute("/apps");

  const site = await screen.findByRole("region", { name: "site" });
  const web = within(site).getByRole("link", { name: "web" }).closest("tr");
  const db = within(site).getByRole("link", { name: "db" }).closest("tr");
  if (!web || !db) throw new Error("no row");
  // jsdom has no CSS: a phone shows only the short label.
  expect(within(web).getByText("12/min · 0.4%")).toHaveClass("max-sm:hidden");
  expect(within(web).getByText("12/min")).toHaveClass("sm:hidden");
  expect(within(web).getByRole("img", { name: "Requests of web, last hour" })).toBeInTheDocument();
  expect(within(web).getByText("Open traffic or log alert")).toBeInTheDocument();
  const cells = within(db).getAllByRole("cell");
  expect(cells[5]).toHaveTextContent(/^-$/);
});
