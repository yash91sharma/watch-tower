import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { LogView } from "@/components/containers/LogView";
import type { LogLine } from "@/lib/logs";
import { logLine } from "@/test/fixtures";

function lines(count: number, stream: LogLine["stream"] = "stdout"): LogLine[] {
  return Array.from({ length: count }, (_, id) => logLine({ id, stream, text: `line ${String(id)}` }));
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

test("the view shows error lines in red and warnings in amber, not stderr", () => {
  render(
    <LogView
      lines={[
        ...lines(1),
        logLine({ id: 1, stream: "stderr", text: "stderr info", level: "info" }),
        logLine({ id: 2, stream: "stdout", text: "boom", level: "error" }),
        logLine({ id: 3, stream: "stdout", text: "dead", level: "fatal" }),
        logLine({ id: 4, stream: "stdout", text: "slow", level: "warn" }),
      ]}
    />,
  );

  expect(screen.getByText("line 0")).not.toHaveClass("text-destructive");
  expect(screen.getByText("stderr info")).not.toHaveClass("text-destructive");
  expect(screen.getByText("boom")).toHaveClass("text-destructive");
  expect(screen.getByText("dead")).toHaveClass("text-destructive");
  expect(screen.getByText("slow")).toHaveClass("text-warning");
});

test("follow mode scrolls to the end when new lines come", () => {
  const { rerender } = render(<LogView lines={lines(2)} />);
  const log = screen.getByRole("log");
  fakeScroll(log);

  rerender(<LogView lines={lines(3)} />);

  expect(log.scrollTop).toBe(900);
  expect(screen.queryByRole("button", { name: "Follow" })).not.toBeInTheDocument();
});

test("scroll up pauses follow. The button starts it again", async () => {
  const user = userEvent.setup();
  const { rerender } = render(<LogView lines={lines(2)} />);
  const log = screen.getByRole("log");
  fakeScroll(log);

  log.scrollTop = 200;
  fireEvent.scroll(log);
  rerender(<LogView lines={lines(3)} />);

  expect(log.scrollTop).toBe(200);
  await user.click(screen.getByRole("button", { name: "Follow" }));
  expect(log.scrollTop).toBe(900);
  expect(screen.queryByRole("button", { name: "Follow" })).not.toBeInTheDocument();
});

test("the Pause button stops follow. The Follow button starts it again", async () => {
  const user = userEvent.setup();
  const { rerender } = render(<LogView lines={lines(2)} />);
  const log = screen.getByRole("log");
  fakeScroll(log);
  log.scrollTop = 200;

  await user.click(screen.getByRole("button", { name: "Pause" }));
  rerender(<LogView lines={lines(3)} />);

  expect(log.scrollTop).toBe(200);
  expect(screen.queryByRole("button", { name: "Pause" })).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Follow" }));
  expect(log.scrollTop).toBe(900);
});

test("a current match that is not in the lines keeps follow on", () => {
  const { rerender } = render(<LogView lines={lines(2)} currentId={null} />);
  const log = screen.getByRole("log");
  fakeScroll(log);

  rerender(<LogView lines={lines(3)} currentId={99} />);

  expect(log.scrollTop).toBe(900);
  expect(screen.getByRole("button", { name: "Pause" })).toBeInTheDocument();
});

test("a current match pauses follow", () => {
  const { rerender } = render(<LogView lines={lines(50)} currentId={null} />);
  fakeScroll(screen.getByRole("log"));

  rerender(<LogView lines={lines(50)} currentId={10} />);

  expect(screen.getByRole("button", { name: "Follow" })).toBeInTheDocument();
});

test("every second line has a stripe color", () => {
  render(<LogView lines={lines(3)} />);

  expect(screen.getByText("line 0")).not.toHaveClass("bg-muted/60");
  expect(screen.getByText("line 1")).toHaveClass("bg-muted/60");
  expect(screen.getByText("line 2")).not.toHaveClass("bg-muted/60");
});

test("the query is marked in the lines, and the current match line has a color", () => {
  render(<LogView lines={lines(3)} query="line 1" currentId={1} />);

  const mark = screen.getByText("line 1", { selector: "mark" });
  expect(mark.parentElement).toHaveClass("bg-accent");
  expect(screen.getByText("line 0")).not.toHaveClass("bg-accent");
});

test("pretty shows JSON object lines formatted", () => {
  const json: LogLine = logLine({ id: 0, stream: "stdout", text: '{"level":"info"}', level: "info" });

  const { rerender } = render(<LogView lines={[json]} />);
  expect(screen.getByRole("log")).toHaveTextContent('{"level":"info"}');

  rerender(<LogView lines={[json]} pretty />);
  expect(screen.getByRole("log").textContent).toContain('{\n  "level": "info"\n}');
});

test("the bar on the log shows Live while it follows", () => {
  render(<LogView lines={lines(2)} />);

  expect(screen.getByText("Live")).toBeInTheDocument();
});

test("when paused, the bar shows the number of new lines", async () => {
  const user = userEvent.setup();
  const { rerender } = render(<LogView lines={lines(2)} />);
  fakeScroll(screen.getByRole("log"));

  await user.click(screen.getByRole("button", { name: "Pause" }));
  expect(screen.getByText("Paused")).toBeInTheDocument();
  rerender(<LogView lines={lines(5)} />);

  expect(screen.getByText("Paused · 3 new lines")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Follow" }));
  expect(screen.getByText("Live")).toBeInTheDocument();
});
