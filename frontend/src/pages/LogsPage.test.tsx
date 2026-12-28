import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import type { LogLine } from "@/lib/logs";
import { logLine, logRecord } from "@/test/fixtures";
import { renderRoute } from "@/test/render";
import { server } from "@/test/server";
import { FakeSse } from "@/test/sse";

const logStream = () => FakeSse.instances.filter((source) => source.url.includes("/logs?")).at(-1);

// jsdom has no layout. TanStack Virtual needs sizes to show rows, and scrollTo.
beforeEach(() => {
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(600);
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(800);
  vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(20);
  Element.prototype.scrollTo = vi.fn();
});
afterEach(() => {
  vi.restoreAllMocks();
});

/** Open the logs page and send the lines: texts, or lines with a level. */
async function openWithLines(lines: (string | Partial<LogLine>)[]) {
  const user = userEvent.setup();
  renderRoute("/containers/web/logs");
  await screen.findByRole("heading", { level: 1, name: "Logs: web" });
  await waitFor(() => {
    expect(logStream()).toBeDefined();
  });
  act(() => {
    for (const line of lines) logStream()?.emit("message", logLine(typeof line === "string" ? { text: line } : line));
  });
  await waitFor(() => {
    expect(rows().length).toBeGreaterThan(0);
  });
  return user;
}

const rows = () =>
  Array.from(screen.getByRole("log").querySelectorAll('[data-part="message"]'), (message) => message.textContent);

test("the current match stays the same when older lines have matches too", async () => {
  server.use(
    http.get("*/api/containers/web/logs/older", () =>
      HttpResponse.json({ records: [logRecord({ text: "old tick" })], more: false }),
    ),
  );
  const user = await openWithLines([{ text: "tick 1", time: "2026-11-02T06:00:00Z" }, "tick 2"]);
  await user.type(screen.getByLabelText("Search"), "tick");
  expect(screen.getByText("2 of 2")).toBeInTheDocument();

  await user.click(screen.getByRole("button", { name: "Load older lines" }));

  expect(await screen.findByText("3 of 3")).toBeInTheDocument();
});

test("the page loads older lines above the first line", async () => {
  server.use(
    http.get("*/api/containers/web/logs/older", () =>
      HttpResponse.json({ records: [logRecord({ text: "old" })], more: false }),
    ),
  );
  const user = await openWithLines([{ text: "live", time: "2026-11-02T06:00:00Z" }]);

  await user.click(screen.getByRole("button", { name: "Load older lines" }));

  expect(await screen.findByText("Start of the log")).toBeInTheDocument();
  expect(rows()).toEqual(["old", "live"]);
});

test("the page shows a stream error", async () => {
  renderRoute("/containers/web/logs");
  await screen.findByRole("heading", { level: 1, name: "Logs: web" });
  await waitFor(() => {
    expect(logStream()).toBeDefined();
  });

  act(() => {
    logStream()?.emit("error", "Docker is not connected");
  });

  expect(await screen.findByRole("alert")).toHaveTextContent("Docker is not connected");
  // The error tells why there are no lines.
  expect(screen.queryByText("No log lines yet.")).not.toBeInTheDocument();
});

test("after a stream error the log says Stopped, not Live, and Try again connects again", async () => {
  const user = await openWithLines(["a"]);
  act(() => {
    logStream()?.emit("error", "Docker is not connected");
  });

  expect(await screen.findByText("Stopped")).toBeInTheDocument();
  expect(screen.queryByText("Live")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Pause" })).not.toBeInTheDocument();
  const old = logStream();
  await user.click(screen.getByRole("button", { name: "Try again" }));

  expect(screen.getByText("Live")).toBeInTheDocument();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  await waitFor(() => {
    expect(logStream()).not.toBe(old);
  });
  expect(rows()).toEqual(["a"]);
});

test("a live log with no lines says so, until the first line comes", async () => {
  renderRoute("/containers/web/logs");
  expect(await screen.findByText("No log lines yet.")).toBeInTheDocument();
  await waitFor(() => {
    expect(logStream()).toBeDefined();
  });

  act(() => {
    logStream()?.emit("message", logLine({ text: "first" }));
  });

  expect(await screen.findByText("first")).toBeInTheDocument();
  expect(screen.queryByText("No log lines yet.")).not.toBeInTheDocument();
});

test("an unknown container shows the API error, not the stream error", async () => {
  server.use(
    http.get("*/api/containers/:name", () =>
      HttpResponse.json({ error: "Not Found", detail: "No container 'web'" }, { status: 404 }),
    ),
    http.get("*/api/containers/:name/logs", () => new HttpResponse(null, { status: 404 })),
  );
  renderRoute("/containers/web/logs");
  await screen.findByRole("heading", { level: 1, name: "Logs: web" });

  await waitFor(() => {
    expect(screen.getByRole("alert")).toHaveTextContent("No container 'web'");
  });
  expect(screen.getAllByRole("alert")).toHaveLength(1);
});

test("search highlights the matches and gives the count, not case-sensitive", async () => {
  const user = await openWithLines(["GET /a", "post /b", "get /c"]);

  await user.type(screen.getByLabelText("Search"), "get");

  expect(screen.getByText("2 of 2")).toBeInTheDocument();
  const marks = within(screen.getByRole("log"))
    .getAllByText(/get/i, { selector: "mark" })
    .map((mark) => mark.textContent);
  expect(marks).toEqual(["GET", "get"]);
});

test("in the live log, a search starts at the newest match. Previous and next go through the matches", async () => {
  const user = await openWithLines(["get 1", "x", "get 2", "get 3"]);
  await user.type(screen.getByLabelText("Search"), "get");
  expect(screen.getByText("3 of 3")).toBeInTheDocument();

  await user.click(screen.getByRole("button", { name: "Previous match" }));
  expect(screen.getByText("2 of 3")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Next match" }));
  expect(screen.getByText("3 of 3")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Next match" }));
  expect(screen.getByText("1 of 3")).toBeInTheDocument();
});

test("a search in the live log pauses it, and an empty search follows it again", async () => {
  const user = await openWithLines(["get 1", "x"]);
  const search = screen.getByLabelText("Search");

  await user.type(search, "get");
  expect(screen.getByRole("button", { name: "Follow" })).toBeInTheDocument();
  await user.clear(search);

  expect(screen.getByRole("button", { name: "Pause" })).toBeInTheDocument();
});

test("in a time window, a search starts at the first match, and Enter goes to the next one", async () => {
  const user = userEvent.setup();
  renderRoute("/containers/web/logs?since=2026-12-23T10:00:00Z&until=2026-12-23T10:10:00Z");
  await waitFor(() => {
    expect(logStream()).toBeDefined();
  });
  act(() => {
    for (const text of ["get 1", "get 2", "get 3"]) logStream()?.emit("message", logLine({ text }));
  });
  await screen.findByText("get 3");

  await user.type(screen.getByLabelText("Search"), "get");
  expect(screen.getByText("1 of 3")).toBeInTheDocument();
  await user.keyboard("{Enter}");
  expect(screen.getByText("2 of 3")).toBeInTheDocument();
});

test("no match says so", async () => {
  const user = await openWithLines(["a", "b"]);

  await user.type(screen.getByLabelText("Search"), "zzz");

  expect(screen.getByText("No match")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Next match" })).toBeDisabled();
});

test("only matches shows only the lines with a match, and is off with no search", async () => {
  const user = await openWithLines(["get 1", "x", "get 2"]);
  expect(screen.getByRole("button", { name: "Only matches" })).toBeDisabled();
  await user.type(screen.getByLabelText("Search"), "get");

  const only = screen.getByRole("button", { name: "Only matches" });
  expect(only).toHaveAttribute("aria-pressed", "false");
  await user.click(only);
  expect(only).toHaveAttribute("aria-pressed", "true");

  await waitFor(() => {
    expect(rows()).toEqual(["get 1", "get 2"]);
  });
});

test("the download button fetches logs.txt and shows an error on failure", async () => {
  let requestedUrl = "";
  server.use(
    http.get("*/api/containers/:name/logs.txt", ({ request }) => {
      requestedUrl = new URL(request.url).pathname;
      return new HttpResponse("log line\n", {
        headers: { "Content-Disposition": 'attachment; filename="my app.log"' },
      });
    }),
  );
  vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:logs");
  vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);

  const user = userEvent.setup();
  renderRoute("/containers/my app/logs");
  const button = await screen.findByRole("button", { name: "Download" });
  await user.click(button);

  expect(requestedUrl).toBe("/api/containers/my%20app/logs.txt");

  server.use(
    http.get("*/api/containers/:name/logs.txt", () => new HttpResponse(null, { status: 500, statusText: "Server Error" })),
  );
  await user.click(button);
  expect(await screen.findByRole("alert")).toHaveTextContent("Server Error");
});

test("the breadcrumb goes back to the container page", async () => {
  const user = userEvent.setup();
  const { router } = renderRoute("/containers/web/logs");
  const crumbs = await screen.findByRole("navigation", { name: "Breadcrumb" });

  expect(within(crumbs).getByRole("link", { name: "Apps" })).toHaveAttribute("href", "/apps");
  expect(within(crumbs).getByText("Logs")).toHaveAttribute("aria-current", "page");
  await user.click(within(crumbs).getByRole("link", { name: "web" }));

  expect(router.state.location.pathname).toBe("/containers/web");
});

test("in the live log, Enter goes to the older match, Shift+Enter to the newer match, and Escape clears", async () => {
  const user = await openWithLines(["get 1", "x", "get 2", "get 3"]);
  const search = screen.getByLabelText("Search");
  await user.type(search, "get");
  expect(screen.getByRole("button", { name: "Previous match" })).toHaveAttribute("title", "Previous match (Enter)");
  expect(screen.getByRole("button", { name: "Next match" })).toHaveAttribute("title", "Next match (Shift+Enter)");

  // IME composition confirmation must not jump to another match.
  fireEvent.keyDown(search, { key: "Enter", isComposing: true });
  expect(screen.getByText("3 of 3")).toBeInTheDocument();
  fireEvent.compositionEnd(search);
  fireEvent.keyDown(search, { key: "Enter" });
  expect(screen.getByText("3 of 3")).toBeInTheDocument();

  // Wait past the Safari compositionend window before testing normal Enter navigation.
  await new Promise((resolve) => setTimeout(resolve, 60));
  await user.keyboard("{Enter}");
  expect(screen.getByText("2 of 3")).toBeInTheDocument();
  await user.keyboard("{Shift>}{Enter}{/Shift}");
  expect(screen.getByText("3 of 3")).toBeInTheDocument();
  await user.keyboard("{Escape}");
  expect(search).toHaveValue("");
});

test("all log controls are in one toolbar", async () => {
  renderRoute("/containers/web/logs");

  const toolbar = await screen.findByRole("toolbar", { name: "Log controls" });
  for (const name of ["Previous match", "Next match", "Only matches"]) {
    expect(within(toolbar).getByRole("button", { name })).toBeInTheDocument();
  }
  expect(within(toolbar).getByLabelText("Search")).toBeInTheDocument();
  expect(within(toolbar).getByRole("button", { name: "Download" })).toBeInTheDocument();
});

const LEVEL_LINES: Partial<LogLine>[] = [
  { text: "ok", level: "info", group: "Info" },
  { text: "boom", level: "error", group: "Error" },
  { text: "at run", level: "error", group: "Error", continues: true },
  { text: "plain", stream: "stderr" },
  { text: "dead", level: "fatal", group: "Error" },
];

test("the legend counts the records of each level, and hides and shows a level", async () => {
  const user = await openWithLines(LEVEL_LINES);
  const legend = within(screen.getByRole("group", { name: "Levels" }));
  expect(legend.getByRole("button", { name: "Error 2" })).toHaveAttribute("aria-pressed", "true");

  await user.click(legend.getByRole("button", { name: "Info 1" }));
  await user.click(legend.getByRole("button", { name: "Other 1" }));

  expect(rows()).toEqual(["boom", "dead"]);
  // The count of a hidden level stays.
  await user.click(legend.getByRole("button", { name: "Info 1" }));
  expect(rows()).toEqual(["ok", "boom", "dead"]);
});

test("search finds only records of the shown levels, also in a stack trace", async () => {
  const user = await openWithLines(LEVEL_LINES);

  await user.type(screen.getByLabelText("Search"), "at run");
  expect(screen.getByText("1 of 1")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Error 2" }));

  expect(screen.getByText("No match")).toBeInTheDocument();
});

test("when the filter hides all records, the log says so", async () => {
  const user = await openWithLines(["a"]);
  expect(screen.queryByText(/^No lines to show/)).not.toBeInTheDocument();

  await user.click(screen.getByRole("button", { name: "Other 1" }));

  expect(screen.getByText("No lines to show. Change the levels or the search.")).toBeInTheDocument();
});

test("a time window in the URL reads only those lines, with no follow", async () => {
  const since = "2026-12-23T10:00:00Z";
  const until = "2026-12-23T10:10:00Z";
  renderRoute(`/containers/web/logs?since=${since}&until=${until}`);
  await screen.findByRole("heading", { level: 1, name: "Logs: web" });

  await waitFor(() => {
    expect(logStream()?.url).toBe(
      `/api/containers/web/logs?tail=10000&follow=false&since=${encodeURIComponent(since)}&until=${encodeURIComponent(until)}`,
    );
  });
  expect(screen.getByText(/^Lines from/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Load older lines" })).not.toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Show the live log" })).toHaveAttribute("href", "/containers/web/logs");
  // No new lines come, so the page does not say "Live".
  expect(screen.queryByText("Live")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Pause" })).not.toBeInTheDocument();
  expect(screen.getByRole("group", { name: "Levels" })).toBeInTheDocument();
});

test("the live log follows the newest line, also after a pause in the time window", async () => {
  const user = userEvent.setup();
  renderRoute("/containers/web/logs?since=2026-12-23T10:00:00Z&until=2026-12-23T10:10:00Z");
  await waitFor(() => {
    expect(logStream()).toBeDefined();
  });
  const window = logStream();
  act(() => {
    window?.emit("message", logLine({ text: "old" }));
  });
  // The open details pause the log.
  await user.click(await screen.findByRole("button", { name: "Details" }));
  expect(screen.getByRole("button", { name: "Details" })).toHaveAttribute("aria-expanded", "true");

  await user.click(screen.getByRole("link", { name: "Show the live log" }));
  await waitFor(() => {
    expect(logStream()).not.toBe(window);
  });
  act(() => {
    logStream()?.emit("message", logLine({ text: "new" }));
  });

  expect(await screen.findByText("new")).toBeInTheDocument();
  expect(screen.getByText("Live")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Details" })).toHaveAttribute("aria-expanded", "false");
});

const NO_LINES = /^No lines in this time window\./;

test("a time window with no lines says so after the end of its stream", async () => {
  renderRoute("/containers/web/logs?since=2026-12-23T10:00:00Z&until=2026-12-23T10:10:00Z");
  await waitFor(() => {
    expect(logStream()).toBeDefined();
  });
  expect(screen.queryByText(NO_LINES)).not.toBeInTheDocument();
  expect(screen.queryByText("No log lines yet.")).not.toBeInTheDocument();

  act(() => {
    logStream()?.disconnect();
  });

  expect(await screen.findByText(NO_LINES)).toBeInTheDocument();
});
