import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { expect, test } from "vitest";

import { containerUsage, groupUsage, history, overview } from "@/test/fixtures";
import { gate } from "@/test/gate";
import { renderRoute } from "@/test/render";
import { server } from "@/test/server";

test("the page shows the VM values and the counts from the API", async () => {
  renderRoute("/");

  const vm = await screen.findByRole("region", { name: "Docker VM" });
  expect(within(vm).getByText("25% (2.8 cores)")).toBeInTheDocument();
  expect(within(vm).getByText("3.2 / 8.0 GiB")).toBeInTheDocument();
  expect(within(vm).getByText("Containers: 2.1 GiB")).toBeInTheDocument();
  expect(within(vm).getByText("0.2 / 4.0 GiB")).toBeInTheDocument();
  expect(within(vm).getByText("217.0 / 461.0 GiB")).toBeInTheDocument();
  expect(within(vm).getByText("Read 12.0 KiB/s, write 48.0 KiB/s")).toBeInTheDocument();
  expect(within(vm).getByText("In 1.2 KiB/s, out 300 B/s")).toBeInTheDocument();
  expect(within(vm).getByText("0.52 / 0.40 / 0.35")).toBeInTheDocument();
  expect(within(vm).getByText("3 d 4 h")).toBeInTheDocument();
  expect(within(vm).getByRole("meter", { name: "CPU" })).toHaveAttribute("aria-valuenow", "25");
  expect(screen.getByRole("link", { name: "1 app" })).toHaveAttribute("href", "/apps");
  expect(screen.getByRole("link", { name: "1 running of 1 containers" })).toHaveAttribute("href", "/apps");
});

test("the VM charts use the shared range", async () => {
  const user = userEvent.setup();
  const ranges: string[] = [];
  server.use(
    http.get("*/api/metrics/vm/history", ({ request }) => {
      const range = new URL(request.url).searchParams.get("range") ?? "";
      ranges.push(range);
      return HttpResponse.json(history({ range: range as "1h" }));
    }),
  );
  renderRoute("/");

  const select = await screen.findByRole("combobox", { name: "Range" });
  await user.selectOptions(select, "24 hours");

  expect(await screen.findByRole("heading", { name: "CPU" })).toBeInTheDocument();
  expect(ranges).toEqual(["1h", "24h"]);
});

test("the app list links to the containers and to the groups on App details", async () => {
  server.use(
    http.get("*/api/metrics/overview", () =>
      HttpResponse.json(
        overview({
          groups: [
            groupUsage(),
            groupUsage({
              label: "Other",
              containers: [containerUsage({ name: "tool", state: "exited", cpu_label: "-", mem_label: "-" })],
            }),
          ],
        }),
      ),
    ),
  );
  renderRoute("/");

  const apps = await screen.findByRole("region", { name: "Apps" });
  expect(within(apps).getByRole("link", { name: "Open site on the Apps page" })).toHaveAttribute("href", "/apps?group=site");
  expect(within(apps).getByRole("link", { name: "web" })).toHaveAttribute("href", "/containers/web");
  expect(within(apps).getByRole("link", { name: "Open Other on the Apps page" })).toHaveAttribute("href", "/apps?group=Other");
  const tool = within(apps).getByRole("link", { name: "tool" }).closest("tr");
  if (!tool) throw new Error("no row");
  expect(within(tool).getByText("exited")).toHaveAttribute("data-variant", "destructive");
  expect(within(within(apps).getByRole("region", { name: "site" })).getByText("CPU 9.1% (1.0 core)")).toBeInTheDocument();
  expect(await within(apps).findByRole("img", { name: "CPU of web, last hour" })).toBeInTheDocument();
  expect(within(apps).getByRole("img", { name: "Memory of web, last hour" })).toBeInTheDocument();
});

test("the app list shows an unhealthy container, in its row and in the group header", async () => {
  server.use(
    http.get("*/api/metrics/overview", () =>
      HttpResponse.json(
        overview({
          groups: [
            groupUsage({
              unhealthy_label: "1 unhealthy",
              containers: [containerUsage(), containerUsage({ name: "api", health: "unhealthy", health_label: "Down" })],
            }),
          ],
        }),
      ),
    ),
  );
  renderRoute("/");

  const site = within(await screen.findByRole("region", { name: "site" }));
  expect(site.getByText("1 unhealthy")).toBeInTheDocument();
  expect(within(site.getByRole("row", { name: /^api/ })).getByText("Down")).toHaveAttribute("data-variant", "destructive");
  // A healthy container has only its state: the badge is for a problem.
  expect(within(site.getByRole("row", { name: /^web/ })).queryByText("healthy")).not.toBeInTheDocument();
});

test("a group header of the app list shows the number of exited containers", async () => {
  server.use(
    http.get("*/api/metrics/overview", () => HttpResponse.json(overview({ groups: [groupUsage({ exited_label: "1 exited" })] }))),
  );
  renderRoute("/");

  const site = within(await screen.findByRole("region", { name: "site" }));
  expect(site.getByText("1 exited")).toBeInTheDocument();
});

function answerGroups() {
  server.use(
    http.get("*/api/metrics/overview", () =>
      HttpResponse.json(
        overview({
          groups: [
            groupUsage(),
            groupUsage({ label: "Other", containers: [containerUsage({ name: "tool" })] }),
          ],
        }),
      ),
    ),
  );
}

test("the button of a group collapses and expands the containers of the group", async () => {
  const user = userEvent.setup();
  answerGroups();
  renderRoute("/");

  const toggle = await screen.findByRole("button", { name: "site" });
  expect(toggle).toHaveAttribute("aria-expanded", "true");

  await user.click(toggle);
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  expect(screen.queryByRole("link", { name: "web" })).not.toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Open site on the Apps page" })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "tool" })).toBeInTheDocument();

  await user.click(toggle);
  expect(toggle).toHaveAttribute("aria-expanded", "true");
  expect(screen.getByRole("link", { name: "web" })).toBeInTheDocument();
});

test("the columns of all group tables line up: fixed layout, same widths", async () => {
  answerGroups();
  renderRoute("/");

  const apps = await screen.findByRole("region", { name: "Apps" });
  const tables = within(apps).getAllByRole("table");
  expect(tables).toHaveLength(2);
  const widths = tables.map((table) => {
    expect(table).toHaveClass("table-fixed");
    return within(table)
      .getAllByRole("columnheader")
      .map((head) => head.className.split(" ").filter((name) => name.startsWith("w-")));
  });
  const [first, second] = widths;
  expect(first).toEqual(second);
  expect(first?.every((names) => names.length === 1)).toBe(true);
});

test("on a phone the memory has the short label, so that the list fits the screen", async () => {
  renderRoute("/");

  const site = within(await screen.findByRole("region", { name: "site" }));
  expect(site.getByText("1.0 / 8.0 GiB")).toHaveClass("max-sm:hidden");
  expect(site.getByText("1.0 GiB")).toHaveClass("sm:hidden");
});

test("a collapsed group stays collapsed when the Overview opens again", async () => {
  const user = userEvent.setup();
  answerGroups();
  const first = renderRoute("/");
  await user.click(await screen.findByRole("button", { name: "site" }));
  first.unmount();

  renderRoute("/");

  expect(await screen.findByRole("button", { name: "site" })).toHaveAttribute("aria-expanded", "false");
  expect(screen.getByRole("button", { name: "Other" })).toHaveAttribute("aria-expanded", "true");
  expect(screen.queryByRole("link", { name: "web" })).not.toBeInTheDocument();
});

test("the Overview and App details keep their collapsed groups apart", async () => {
  localStorage.setItem("wt.collapsedGroups", JSON.stringify(["site"]));
  answerGroups();
  renderRoute("/");

  expect(await screen.findByRole("button", { name: "site" })).toHaveAttribute("aria-expanded", "true");
});

test("before the first poll the page says that there are no VM values", async () => {
  server.use(http.get("*/api/metrics/overview", () => HttpResponse.json(overview({ vm: null }))));
  renderRoute("/");

  expect(await screen.findByText("No VM values yet. WT gets them at the next poll.")).toBeInTheDocument();
});

test("with no containers the page shows the empty text", async () => {
  server.use(http.get("*/api/metrics/overview", () => HttpResponse.json(overview({ groups: [] }))));
  renderRoute("/");

  expect(await screen.findByText(/No containers\./)).toBeInTheDocument();
});

test("the page shows the error of the API", async () => {
  server.use(
    http.get("*/api/metrics/overview", () =>
      HttpResponse.json({ error: "Internal Server Error", detail: "An error occurred. See the WT log." }, { status: 500 }),
    ),
  );
  renderRoute("/");

  expect(await screen.findByRole("alert")).toHaveTextContent("An error occurred. See the WT log.");
});

test("the (i) button opens the help: What, Read and Why for each VM tile, and the X at the top closes it", async () => {
  const user = userEvent.setup();
  renderRoute("/");

  await user.click(await screen.findByRole("button", { name: "What the metrics mean" }));

  const help = screen.getByRole("dialog", { name: "How to read the metrics" });
  const headings = within(help).getAllByRole("heading", { level: 3 });
  expect(headings.map((heading) => heading.textContent)).toEqual([
    "CPU",
    "Memory",
    "Swap",
    "Disk",
    "Disk I/O",
    "Network",
    "Load",
    "Uptime",
  ]);
  const terms = within(help)
    .getAllByRole("term")
    .map((term) => term.textContent);
  expect(terms).toEqual(headings.flatMap(() => ["What", "Read", "Why"]));

  // The only close control is above the list, so the admin does not scroll to it.
  const close = within(help).getByRole("button", { name: "Close" });
  const cpu = within(help).getByRole("heading", { name: "CPU" });
  expect(close.compareDocumentPosition(cpu) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  await user.click(close);
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});

test("Collapse all and Expand all change all groups of the app list, and the change stays", async () => {
  const user = userEvent.setup();
  answerGroups();
  const first = renderRoute("/");
  const apps = await screen.findByRole("region", { name: "Apps" });

  await user.click(within(apps).getByRole("button", { name: "Collapse all" }));
  expect(screen.getByRole("button", { name: "site" })).toHaveAttribute("aria-expanded", "false");
  expect(screen.getByRole("button", { name: "Other" })).toHaveAttribute("aria-expanded", "false");
  first.unmount();

  renderRoute("/");
  expect(await screen.findByRole("button", { name: "site" })).toHaveAttribute("aria-expanded", "false");
  expect(screen.getByRole("button", { name: "Other" })).toHaveAttribute("aria-expanded", "false");

  await user.click(screen.getByRole("button", { name: "Expand all" }));
  expect(screen.getByRole("button", { name: "site" })).toHaveAttribute("aria-expanded", "true");
  expect(screen.getByRole("button", { name: "Other" })).toHaveAttribute("aria-expanded", "true");
  expect(screen.getByRole("link", { name: "web" })).toBeInTheDocument();
});

test("invalid collapsed group data in localStorage falls back to all groups open", async () => {
  answerGroups();
  localStorage.setItem("wt.overviewCollapsedGroups", "{bad json");
  const first = renderRoute("/");
  expect(await screen.findByRole("button", { name: "site" })).toHaveAttribute("aria-expanded", "true");
  first.unmount();

  localStorage.setItem("wt.overviewCollapsedGroups", '"not-an-array"');
  renderRoute("/");
  expect(await screen.findByRole("button", { name: "site" })).toHaveAttribute("aria-expanded", "true");
});

test("sort by and chart view toggle call the API and persist in localStorage", async () => {
  const user = userEvent.setup();
  const sorts: (string | null)[] = [];
  const views: (string | null)[] = [];
  server.use(
    http.get("*/api/metrics/overview", ({ request }) => {
      sorts.push(new URL(request.url).searchParams.get("sort"));
      return HttpResponse.json(overview());
    }),
    http.get("*/api/metrics/vm/history", ({ request }) => {
      const url = new URL(request.url);
      views.push(url.searchParams.get("view"));
      return HttpResponse.json(history({ range: (url.searchParams.get("range") ?? "1h") as "1h" }));
    }),
  );

  const first = renderRoute("/");
  const sortSelect = await screen.findByLabelText("Sort apps by");
  await user.selectOptions(sortSelect, "cpu");
  await user.click(screen.getByRole("button", { name: "By app" }));

  expect(localStorage.getItem("wt.overviewSort")).toBe("cpu");
  expect(localStorage.getItem("wt.vmChartView")).toBe("by_app");
  expect(sorts).toContain("cpu");
  expect(views).toContain("by_app");
  first.unmount();

  renderRoute("/");
  expect(await screen.findByLabelText("Sort apps by")).toHaveValue("cpu");
  expect(await screen.findByRole("button", { name: "By app" })).toHaveAttribute("aria-pressed", "true");
});

test("a sort change keeps the app list on the screen, shown as busy, until the new order comes", async () => {
  const user = userEvent.setup();
  const site = groupUsage();
  const other = groupUsage({ label: "Other", containers: [containerUsage({ name: "tool" })] });
  const slow = gate();
  server.use(
    http.get("*/api/metrics/overview", async ({ request }) => {
      if (new URL(request.url).searchParams.get("sort") !== "cpu") {
        return HttpResponse.json(overview({ groups: [site, other] }));
      }
      await slow.promise;
      return HttpResponse.json(overview({ groups: [other, site] }));
    }),
  );
  renderRoute("/");

  const apps = await screen.findByRole("region", { name: "Apps" });
  const groupNames = () => within(apps).getAllByRole("button", { name: /^(site|Other)$/ }).map((item) => item.textContent);
  await user.selectOptions(within(apps).getByLabelText("Sort apps by"), "cpu");

  // The old order stays: the page does not get shorter, so the scroll position stays.
  expect(screen.queryByText("Loading…")).not.toBeInTheDocument();
  expect(groupNames()).toEqual(["site", "Other"]);
  const list = within(apps).getByRole("button", { name: "site" }).closest("[aria-busy]");
  expect(list).toHaveAttribute("aria-busy", "true");

  slow.release();
  await waitFor(() => {
    expect(list).toHaveAttribute("aria-busy", "false");
  });
  expect(groupNames()).toEqual(["Other", "site"]);
});

test("on a touch screen, the sort select is large enough to tap", async () => {
  renderRoute("/");

  expect(await screen.findByLabelText("Sort apps by")).toHaveClass("pointer-coarse:h-10");
});

test("the Traffic section shows the tiles with the worst app, and the least used apps", async () => {
  const traffic = {
    title: "Traffic (24 h)",
    tiles: [
      { key: "requests", label: "Requests", value_label: "8,100", app_label: "photos: 8,000", path: "/apps?group=photos" },
      { key: "slowest", label: "Slowest app (p95)", value_label: "-", app_label: null, path: null },
    ],
    least_used_label: "Least used in 30 days: docs (3 requests), wiki (40)",
  };
  server.use(http.get("*/api/metrics/overview", () => HttpResponse.json(overview({ traffic }))));
  renderRoute("/");

  const section = await screen.findByRole("region", { name: "Traffic (24 h)" });
  const requests = within(section).getByRole("group", { name: "Requests" });
  expect(within(requests).getByText("8,100")).toBeInTheDocument();
  expect(within(requests).getByRole("link", { name: "photos: 8,000" })).toHaveAttribute("href", "/apps?group=photos");
  const slowest = within(section).getByRole("group", { name: "Slowest app (p95)" });
  expect(within(slowest).getByText("-")).toBeInTheDocument();
  expect(within(slowest).queryByRole("link")).not.toBeInTheDocument();
  expect(within(section).getByText("Least used in 30 days: docs (3 requests), wiki (40)")).toBeInTheDocument();
});

test("with no traffic the page has no Traffic section", async () => {
  renderRoute("/");

  await screen.findByRole("region", { name: "Docker VM" });
  expect(screen.queryByRole("region", { name: "Traffic (24 h)" })).not.toBeInTheDocument();
});
