import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { LogView } from "@/components/containers/LogView";
import { groupLines, type LogGroup, type LogLine } from "@/lib/logs";
import { logLine } from "@/test/fixtures";

function groups(count: number): LogGroup[] {
  return groupLines(Array.from({ length: count }, (_, id) => logLine({ id, text: `line ${String(id)}` })));
}

// TanStack Virtual reads the size of the scroll element (client size) and of each row
// (offsetHeight). jsdom gives 0, so no row shows.
beforeEach(() => {
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(600);
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(800);
  vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(20);
});
afterEach(() => {
  vi.restoreAllMocks();
});

/** jsdom has no layout: give the scroll element fixed sizes and a working scrollTop. */
function fakeScroll(element: HTMLElement) {
  let top = 0;
  Object.defineProperty(element, "scrollHeight", { configurable: true, value: 1000 });
  Object.defineProperty(element, "clientHeight", { configurable: true, value: 100 });
  Object.defineProperty(element, "scrollTop", {
    configurable: true,
    get: () => top,
    set: (value: number) => {
      top = Math.min(value, 900);
    },
  });
}

/** Scroll to this position, as the user does. */
function scrollTo(element: HTMLElement, top: number) {
  element.scrollTop = top;
  fireEvent.scroll(element);
}

/** The colored box of the row with this text. */
function row(text: string): Element {
  const box = screen.getByText(text).closest("[data-index]")?.firstElementChild;
  if (!box) throw new Error(`No row ${text}`);
  return box;
}

test("error rows are red and warning rows yellow, not stderr", () => {
  const lines: LogLine[] = [
    logLine({ id: 0, text: "plain" }),
    logLine({ id: 1, stream: "stderr", text: "stderr info", level: "info", group: "Info" }),
    logLine({ id: 2, text: "boom", level: "error", group: "Error" }),
    logLine({ id: 3, text: "dead", level: "fatal", group: "Error" }),
    logLine({ id: 4, text: "slow", level: "warn", group: "Warning" }),
  ];
  render(<LogView groups={groupLines(lines)} />);

  for (const text of ["plain", "stderr info"]) {
    expect(row(text)).not.toHaveClass("bg-log-error");
    expect(row(text)).not.toHaveClass("bg-log-warning");
  }
  expect(row("boom")).toHaveClass("bg-log-error", "border-log-error-bar");
  expect(row("dead")).toHaveClass("bg-log-error");
  expect(row("slow")).toHaveClass("bg-log-warning", "border-log-warning-bar");
});

test("a row shows the time, the level and the message", () => {
  const time = new Date().toISOString();
  const line = logLine({ time, text: "12:00 ERROR db down", message: "db down", level: "error", group: "Error" });
  render(<LogView groups={groupLines([line])} />);

  expect(row("db down")).toHaveTextContent(/^\d\d:\d\d:\d\d\s*error\s*db down$/);
  expect(screen.queryByText(/12:00 ERROR/)).not.toBeInTheDocument();
});

test("a log with lines that are not from today shows the date", () => {
  const line = logLine({ time: "2026-01-02T12:00:00Z", text: "old" });
  render(<LogView groups={groupLines([line])} />);

  expect(row("old")).toHaveTextContent(/Jan 0\d \d\d:\d\d:\d\d/);
});

const trace = [
  logLine({ id: 0, text: "Job failed", level: "error", group: "Error" }),
  logLine({ id: 1, text: "    at run", level: "error", group: "Error", continues: true }),
  logLine({ id: 2, text: "    at tick", level: "error", group: "Error", continues: true }),
  logLine({ id: 3, text: "next" }),
];

test("a stack trace is closed at first. The button opens and closes it", async () => {
  const user = userEvent.setup();
  render(<LogView groups={groupLines(trace)} />);
  expect(screen.queryByText(/at run/)).not.toBeInTheDocument();

  const button = screen.getByRole("button", { name: "2 more lines" });
  expect(button).toHaveAttribute("aria-expanded", "false");
  await user.click(button);

  expect(screen.getByText(/at run/).textContent).toBe("    at run\n    at tick");
  expect(button).toHaveAttribute("aria-expanded", "true");
  // The log does not scroll away from the open row.
  expect(screen.getByRole("button", { name: "Follow" })).toBeInTheDocument();
  await user.click(button);
  expect(screen.queryByText(/at run/)).not.toBeInTheDocument();
});

test("a match in a closed stack trace opens it. The user can close it", async () => {
  const user = userEvent.setup();
  const { rerender } = render(<LogView groups={groupLines(trace)} query="failed" currentId={0} />);
  expect(screen.queryByText(/at run/)).not.toBeInTheDocument();

  rerender(<LogView groups={groupLines(trace)} query="at tick" currentId={0} />);

  expect(screen.getByText("at tick", { selector: "mark" })).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "2 more lines" }));
  expect(screen.queryByText("at tick", { selector: "mark" })).not.toBeInTheDocument();
});

test("follow mode scrolls to the end when new lines come", () => {
  const { rerender } = render(<LogView groups={groups(2)} />);
  const log = screen.getByRole("log");
  fakeScroll(log);

  rerender(<LogView groups={groups(3)} />);

  expect(log.scrollTop).toBe(900);
  expect(screen.queryByRole("button", { name: "Follow" })).not.toBeInTheDocument();
});

test("scroll up pauses follow. The button starts it again", async () => {
  const user = userEvent.setup();
  const { rerender } = render(<LogView groups={groups(2)} />);
  const log = screen.getByRole("log");
  fakeScroll(log);

  scrollTo(log, 900);
  scrollTo(log, 200);
  rerender(<LogView groups={groups(3)} />);

  expect(log.scrollTop).toBe(200);
  await user.click(screen.getByRole("button", { name: "Follow" }));
  expect(log.scrollTop).toBe(900);
  expect(screen.queryByRole("button", { name: "Follow" })).not.toBeInTheDocument();
});

test("a scroll down to the end starts follow again", () => {
  render(<LogView groups={groups(2)} />);
  const log = screen.getByRole("log");
  fakeScroll(log);
  scrollTo(log, 900);
  scrollTo(log, 200);
  scrollTo(log, 500);
  expect(screen.getByRole("button", { name: "Follow" })).toBeInTheDocument();

  scrollTo(log, 900);

  expect(screen.getByRole("button", { name: "Pause" })).toBeInTheDocument();
});

test("rows that become higher do not pause follow", () => {
  // Rows with wrapped text are higher than the estimate. So after the scroll to the end,
  // the end moves down, and the view is not at the end.
  render(<LogView groups={groups(2)} />);
  const log = screen.getByRole("log");
  fakeScroll(log);

  scrollTo(log, 600);

  expect(screen.getByRole("button", { name: "Pause" })).toBeInTheDocument();
});

test("the Pause button stops follow. The Follow button starts it again", async () => {
  const user = userEvent.setup();
  const { rerender } = render(<LogView groups={groups(2)} />);
  const log = screen.getByRole("log");
  fakeScroll(log);
  log.scrollTop = 200;

  await user.click(screen.getByRole("button", { name: "Pause" }));
  rerender(<LogView groups={groups(3)} />);

  expect(log.scrollTop).toBe(200);
  expect(screen.queryByRole("button", { name: "Pause" })).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Follow" }));
  expect(log.scrollTop).toBe(900);
});

test("a current match that is not in the lines keeps follow on", () => {
  const { rerender } = render(<LogView groups={groups(2)} currentId={null} />);
  const log = screen.getByRole("log");
  fakeScroll(log);

  rerender(<LogView groups={groups(3)} currentId={99} />);

  expect(log.scrollTop).toBe(900);
  expect(screen.getByRole("button", { name: "Pause" })).toBeInTheDocument();
});

test("a current match pauses follow", () => {
  const { rerender } = render(<LogView groups={groups(50)} currentId={null} />);
  fakeScroll(screen.getByRole("log"));

  rerender(<LogView groups={groups(50)} currentId={10} />);

  expect(screen.getByRole("button", { name: "Follow" })).toBeInTheDocument();
});

test("a search does not follow at the end of the log, so that the match stays in view", () => {
  const { rerender } = render(<LogView groups={groups(50)} />);
  const log = screen.getByRole("log");
  fakeScroll(log);

  rerender(<LogView groups={groups(50)} query="line 49" currentId={49} />);
  // The scroll to the match stops at the end.
  scrollTo(log, 900);

  expect(screen.getByRole("button", { name: "Follow" })).toBeInTheDocument();
});

test("a search adds space after the last line, so that the newest match can go to the middle", async () => {
  const user = userEvent.setup();
  const space = () => document.querySelector('[data-part="search-space"]');
  const { rerender } = render(<LogView groups={groups(50)} />);
  expect(space()).toBeNull();

  rerender(<LogView groups={groups(50)} query="line 49" currentId={49} />);
  expect(space()).not.toBeNull();

  // Follow shows the last line at the end of the view, with no space.
  await user.click(screen.getByRole("button", { name: "Follow" }));
  expect(space()).toBeNull();
});

test("the end of a search starts follow again, if the search paused it", () => {
  const { rerender } = render(<LogView groups={groups(50)} />);
  const log = screen.getByRole("log");
  fakeScroll(log);
  rerender(<LogView groups={groups(50)} query="line 10" currentId={10} />);
  expect(screen.getByRole("button", { name: "Follow" })).toBeInTheDocument();

  rerender(<LogView groups={groups(50)} />);

  expect(screen.getByRole("button", { name: "Pause" })).toBeInTheDocument();
  expect(log.scrollTop).toBe(900);
});

test("the end of a search does not start follow, if the user paused the log before the search", async () => {
  const user = userEvent.setup();
  const { rerender } = render(<LogView groups={groups(50)} />);
  fakeScroll(screen.getByRole("log"));
  await user.click(screen.getByRole("button", { name: "Pause" }));

  rerender(<LogView groups={groups(50)} query="line 10" currentId={10} />);
  rerender(<LogView groups={groups(50)} />);

  expect(screen.getByRole("button", { name: "Follow" })).toBeInTheDocument();
});

test("the end of a search in a time window keeps the scroll position", () => {
  const { rerender } = render(<LogView live={false} groups={groups(50)} />);
  const log = screen.getByRole("log");
  fakeScroll(log);
  rerender(<LogView live={false} groups={groups(50)} query="line 10" currentId={10} />);
  scrollTo(log, 200);

  rerender(<LogView live={false} groups={groups(50)} />);

  expect(log.scrollTop).toBe(200);
});

test("every second record has a stripe color", () => {
  render(<LogView groups={groups(3)} />);

  expect(row("line 0")).not.toHaveClass("bg-log-stripe");
  expect(row("line 1")).toHaveClass("bg-log-stripe");
  expect(row("line 2")).not.toHaveClass("bg-log-stripe");
});

test("the query is marked in the rows, and the current match has an outline", () => {
  render(<LogView groups={groups(3)} query="line 1" currentId={1} />);

  expect(screen.getByText("line 1", { selector: "mark" })).toBeInTheDocument();
  expect(row("line 1")).toHaveClass("outline-primary");
  expect(row("line 0")).not.toHaveClass("outline-primary");
});

test("the bar on the log shows the legend, and Live while it follows", () => {
  render(<LogView groups={groups(2)} legend={<p>The legend</p>} />);

  expect(screen.getByText("The legend")).toBeInTheDocument();
  expect(screen.getByText("Live")).toBeInTheDocument();
  expect(within(screen.getByRole("log")).queryByText("Live")).not.toBeInTheDocument();
});

test("when paused, the bar shows the number of new lines", async () => {
  const user = userEvent.setup();
  const { rerender } = render(<LogView groups={groups(2)} />);
  fakeScroll(screen.getByRole("log"));

  await user.click(screen.getByRole("button", { name: "Pause" }));
  expect(screen.getByText("Paused")).toBeInTheDocument();
  rerender(<LogView groups={groups(5)} />);

  expect(screen.getByText("Paused · 3 new lines")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Follow" }));
  expect(screen.getByText("Live")).toBeInTheDocument();
});

const json = logLine({ id: 0, text: '{"msg":"db down","ms":12}', message: "db down", fields: { ms: "12" } });
const details = () => document.querySelector('[data-part="details"]');

test("a click on a row or on its button shows the details, and hides them again", async () => {
  const user = userEvent.setup();
  render(<LogView groups={groupLines([json, logLine({ id: 1, text: "next" })])} />);
  expect(details()).toBeNull();

  await user.click(screen.getByText("db down"));
  expect(details()).toHaveTextContent("ms");
  expect(screen.getByRole("button", { name: "Follow" })).toBeInTheDocument();
  // A click in the details, for example to select text, does not close them.
  await user.click(screen.getByText("Original line"));
  expect(details()).not.toBeNull();

  const [button] = screen.getAllByRole("button", { name: "Details" });
  expect(button).toHaveAttribute("aria-expanded", "true");
  if (button) await user.click(button);
  expect(details()).toBeNull();
});

test("a click that selects text does not open the details", async () => {
  const user = userEvent.setup();
  render(<LogView groups={groupLines([json])} />);
  vi.spyOn(window, "getSelection").mockReturnValue({ isCollapsed: false } as Selection);

  await user.click(screen.getByText("db down"));

  expect(details()).toBeNull();
});

test("a match that is only in the original line opens the details", () => {
  const { rerender } = render(<LogView groups={groupLines([json])} query="down" currentId={0} />);
  expect(details()).toBeNull();

  rerender(<LogView groups={groupLines([json])} query='"ms":12' currentId={0} />);

  expect(screen.getByText('"ms":12', { selector: "mark" })).toBeInTheDocument();
});

test("a scroll near the start asks for older lines, but not in follow mode", () => {
  const onStart = vi.fn();
  render(<LogView groups={groups(2)} start={<p>The start</p>} onStart={onStart} />);
  const log = screen.getByRole("log");
  fakeScroll(log);
  expect(within(log).getByText("The start")).toBeInTheDocument();

  scrollTo(log, 900);
  scrollTo(log, 500);
  expect(onStart).not.toHaveBeenCalled();
  scrollTo(log, 50);

  expect(onStart).toHaveBeenCalledTimes(1);
});

test("a row shows the short fields after the message, and a match in them does not open the details", () => {
  const done = logLine({ text: '{"msg":"job done","ms":53}', message: "job done", summary: "ms=53" });
  render(<LogView groups={groupLines([done, logLine({ id: 1, text: "plain" })])} query="ms=5" currentId={0} />);

  const parts = document.querySelectorAll('[data-part="summary"]');
  expect(Array.from(parts, (part) => part.textContent)).toEqual(["ms=53"]);
  expect(screen.getByText("ms=5", { selector: "mark" })).toBeInTheDocument();
  expect(details()).toBeNull();
});
