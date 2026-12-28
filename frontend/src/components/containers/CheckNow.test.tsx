import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { expect, test } from "vitest";

import { formatTime } from "@/lib/time";
import { renderRoute } from "@/test/render";
import { server } from "@/test/server";
import { FakeSse } from "@/test/sse";

const LAST_RUN = "2026-11-02T06:00:00Z";

function status(running: boolean, lastRun: string | null = LAST_RUN) {
  return { running, last_run: lastRun, counts: {} };
}

test("the bar shows the last check time", async () => {
  server.use(http.get("*/api/checks/status", () => HttpResponse.json(status(false))));
  renderRoute("/apps");

  // A check of more than 7 days ago shows the date.
  expect((await screen.findByText(formatTime(LAST_RUN))).parentElement).toHaveTextContent(`Last check: ${formatTime(LAST_RUN)}`);
  expect(screen.getByRole("button", { name: "Check now" })).toBeEnabled();
});

test("a recent check shows how long ago it was", async () => {
  const lastRun = new Date(Date.now() - 3 * 60_000).toISOString();
  server.use(http.get("*/api/checks/status", () => HttpResponse.json(status(false, lastRun))));
  renderRoute("/apps");

  expect(await screen.findByText("3 minutes ago")).toHaveAttribute("title", formatTime(lastRun));
  expect(screen.getByText(/^Last check:/)).toHaveTextContent("Last check: 3 minutes ago");
});

test("with no check yet, the bar shows never", async () => {
  server.use(http.get("*/api/checks/status", () => HttpResponse.json(status(false, null))));
  renderRoute("/apps");

  expect(await screen.findByText("Last check: never")).toBeInTheDocument();
});

test("the button is off during a run", async () => {
  server.use(http.get("*/api/checks/status", () => HttpResponse.json(status(true))));
  renderRoute("/apps");

  expect(await screen.findByText("Checking…")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Check now" })).toBeDisabled();
});

test("Check now starts a run. The end of the run turns the button on", async () => {
  let running = false;
  server.use(
    http.get("*/api/checks/status", () => HttpResponse.json(status(running))),
    http.post("*/api/checks", () => {
      running = true;
      return HttpResponse.json(status(true), { status: 202 });
    }),
  );
  const user = userEvent.setup();
  renderRoute("/apps");
  expect((await screen.findByText(formatTime(LAST_RUN))).parentElement).toHaveTextContent(`Last check: ${formatTime(LAST_RUN)}`);

  await user.click(screen.getByRole("button", { name: "Check now" }));

  expect(await screen.findByText("Checking…")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Check now" })).toBeDisabled();

  running = false;
  act(() => {
    FakeSse.last.emit("check", { running: false });
  });
  await waitFor(() => {
    expect(screen.getByRole("button", { name: "Check now" })).toBeEnabled();
  });
});

test("a failed start shows the error", async () => {
  server.use(
    http.get("*/api/checks/status", () => HttpResponse.json(status(false))),
    http.post("*/api/checks", () =>
      HttpResponse.json({ error: "Conflict", detail: "A check is running" }, { status: 409 }),
    ),
  );
  const user = userEvent.setup();
  renderRoute("/apps");

  await user.click(await screen.findByRole("button", { name: "Check now" }));

  expect(await screen.findByRole("alert")).toHaveTextContent("A check is running");
});

/** Two apps, and a check that runs until `end`. It keeps the group of each request. */
function answerApps() {
  let running = false;
  const requests: (string | null)[] = [];
  server.use(
    http.get("*/api/checks/status", () => HttpResponse.json(status(running))),
    http.get("*/api/containers", () =>
      HttpResponse.json(["media", "site"].map((label) => ({ project: label, label, update: "none", containers: [] }))),
    ),
    http.post("*/api/checks", ({ request }) => {
      requests.push(new URL(request.url).searchParams.get("group"));
      running = true;
      return HttpResponse.json(status(true), { status: 202 });
    }),
  );
  return {
    requests,
    end: () => {
      running = false;
      act(() => {
        FakeSse.last.emit("check", { running: false });
      });
    },
  };
}

const app = async (name: string) => within(await screen.findByRole("region", { name }));

test("the Check now button of an app checks only that app", async () => {
  const { requests } = answerApps();
  const user = userEvent.setup();
  renderRoute("/apps");

  await user.click(await screen.findByRole("button", { name: "Check now: media" }));

  expect(await (await app("media")).findByText("Checking…")).toBeInTheDocument();
  expect(requests).toEqual(["media"]);
  expect(screen.getByRole("button", { name: "Check now: media" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Check now" })).toBeDisabled();
});

test("the app of the last check shows the progress and the end of the check, next to its button", async () => {
  const { end } = answerApps();
  const user = userEvent.setup();
  renderRoute("/apps");
  const media = await app("media");
  const site = await app("site");
  expect(media.queryByRole("status")).not.toBeInTheDocument();

  await user.click(media.getByRole("button", { name: "Check now: media" }));
  expect(await media.findByRole("status")).toHaveTextContent("Checking…");
  expect(site.queryByRole("status")).not.toBeInTheDocument();
  end();
  await waitFor(() => {
    expect(media.getByRole("status")).toHaveTextContent("Checked just now");
  });

  // A check of another app: the text moves to that app.
  await user.click(site.getByRole("button", { name: "Check now: site" }));
  expect(await site.findByRole("status")).toHaveTextContent("Checking…");
  expect(media.queryByRole("status")).not.toBeInTheDocument();
  end();
  await waitFor(() => {
    expect(site.getByRole("status")).toHaveTextContent("Checked just now");
  });
});

test("a failed check of an app shows its error and no result", async () => {
  answerApps();
  server.use(
    http.post("*/api/checks", () =>
      HttpResponse.json({ error: "Conflict", detail: "A check is running" }, { status: 409 }),
    ),
  );
  const user = userEvent.setup();
  renderRoute("/apps");
  const media = await app("media");

  await user.click(media.getByRole("button", { name: "Check now: media" }));

  expect(await media.findByRole("alert")).toHaveTextContent("A check is running");
  expect(media.queryByRole("status")).not.toBeInTheDocument();
});
