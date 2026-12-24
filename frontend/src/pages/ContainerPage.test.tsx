import { act, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { expect, test } from "vitest";

import type { ContainerDetail, History } from "@/api/types";
import { formatTime } from "@/lib/time";
import { containerDetail, history } from "@/test/fixtures";
import { gate } from "@/test/gate";
import { renderRoute } from "@/test/render";
import { server } from "@/test/server";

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

test("the page shows the events of the last 7 days, newest first", async () => {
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

  const events = within(await screen.findByRole("region", { name: "Events (last 7 days)" }));
  const items = events.getAllByRole("listitem").map((item) => item.textContent);
  // A recent time shows how long ago it was. The full time is on hover.
  expect(items).toEqual(["5 minutes ago: Healthy again", "2 hours ago: Unhealthy"]);
  expect(events.getByText("5 minutes ago")).toHaveAttribute("title", formatTime(recovered));
});

test("with no events, the page says so", async () => {
  answer(containerDetail());
  renderRoute("/containers/web");

  expect(await screen.findByText("No events in the last 7 days.")).toBeInTheDocument();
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
