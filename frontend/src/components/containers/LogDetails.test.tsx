import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test, vi } from "vitest";

import { LogDetails } from "@/components/containers/LogDetails";
import { formatFullTime } from "@/lib/time";
import { logLine } from "@/test/fixtures";

const time = "2026-01-02T12:00:00.123456Z";
const line = logLine({
  time,
  stream: "stderr",
  text: '{"msg":"db down","ms":12}',
  message: "db down",
  fields: { ms: "12", err: '{\n  "code": 5\n}' },
});
const part = logLine({ id: 1, text: "  at run", continues: true });

test("the details show the full time, the stream, the fields and the original line", () => {
  render(<LogDetails group={{ line, more: [] }} query="down" />);

  const values = Array.from(document.querySelectorAll("dt"), (name) => [name.textContent, name.nextSibling?.textContent]);
  expect(values).toEqual([
    ["Time", formatFullTime(time)],
    ["Stream", "stderr"],
    ["ms", "12"],
    ["err", '{\n  "code": 5\n}'],
  ]);
  expect(screen.getByText("Original line").nextSibling).toHaveTextContent('{"msg":"db down","ms":12}');
  expect(screen.getByText("down", { selector: "mark" })).toBeInTheDocument();
});

test("a line that is its own message has no original line", () => {
  render(<LogDetails group={{ line: logLine({ text: "tick" }), more: [] }} query="" />);

  expect(screen.queryByText("Original line")).not.toBeInTheDocument();
});

test("Copy copies the original line with its stack trace, and shows a failure", async () => {
  const user = userEvent.setup();
  const write = vi.spyOn(navigator.clipboard, "writeText");
  render(<LogDetails group={{ line, more: [part] }} query="" />);

  await user.click(screen.getByRole("button", { name: "Copy" }));
  expect(write).toHaveBeenCalledExactlyOnceWith(`${line.text}\n  at run`);
  expect(await screen.findByRole("status")).toHaveTextContent("Copied.");

  write.mockRejectedValueOnce(new Error("not allowed"));
  await user.click(screen.getByRole("button", { name: "Copy" }));
  expect(screen.getByRole("status")).toHaveTextContent("Copy failed.");
});
