import { expect, test } from "vitest";

import {
  appendLines,
  countAfter,
  countLevels,
  groupLines,
  hasMatch,
  hiddenMatch,
  highlight,
  isAfter,
  LEVEL_GROUPS,
  matchingGroups,
  MAX_LINES,
  parseLine,
  prependLines,
} from "@/lib/logs";
import { logLine, logRecord } from "@/test/fixtures";

const line = (id: number) => logLine({ id, text: `line ${String(id)}` });

test("parseLine reads the SSE data and adds the id", () => {
  const data = JSON.stringify({ time: "2026-11-02T06:00:00Z", stream: "stderr", text: "boom" });

  expect(parseLine(data, 7)).toEqual({ id: 7, time: "2026-11-02T06:00:00Z", stream: "stderr", text: "boom" });
});

test("appendLines adds the new lines at the end", () => {
  expect(appendLines([line(1)], [line(2), line(3)]).map((item) => item.id)).toEqual([1, 2, 3]);
});

test("a full buffer drops the oldest 1,000 lines at once", () => {
  const old = Array.from({ length: MAX_LINES - 1 }, (_, index) => line(index));

  const full = appendLines(old, [line(MAX_LINES - 1)]);
  const lines = appendLines(full, [line(MAX_LINES)]);

  expect(MAX_LINES).toBe(10_000);
  expect(full).toHaveLength(MAX_LINES);
  expect(lines).toHaveLength(9_000);
  expect(lines.at(-1)?.id).toBe(MAX_LINES);
});

const trace = [
  logLine({ id: 0, text: "  at cut", continues: true, group: "Error" }),
  logLine({ id: 1, text: "ERROR: Job Failed", message: "Job Failed", group: "Error" }),
  logLine({ id: 2, text: "  at run", continues: true, group: "Error" }),
  logLine({ id: 3, text: "  at tick", continues: true, group: "Error" }),
  logLine({ id: 4, text: "INFO: next run", message: "next run", group: "Info" }),
];

test("groupLines puts the lines of a stack trace in their record", () => {
  const groups = groupLines(trace);

  expect(groups.map(({ line, more }) => [line.id, more.map((part) => part.id)])).toEqual([
    [0, []],
    [1, [2, 3]],
    [4, []],
  ]);
});

test("groupLines puts a line in the last record of its stream", () => {
  const groups = groupLines([
    logLine({ id: 0, stream: "stderr", text: "ERROR: job failed" }),
    logLine({ id: 1, stream: "stdout", text: "tick" }),
    logLine({ id: 2, stream: "stderr", text: "  at run", continues: true }),
    logLine({ id: 3, stream: "stdout", text: "tock" }),
  ]);

  expect(groups.map(({ line, more }) => [line.id, more.map((part) => part.id)])).toEqual([
    [0, [2]],
    [1, []],
    [3, []],
  ]);
});

test("countLevels counts the records, not the lines", () => {
  expect(countLevels(groupLines(trace))).toEqual({ Error: 2, Warning: 0, Info: 1, Debug: 0, Other: 0 });
  expect(Object.keys(countLevels([]))).toEqual(LEVEL_GROUPS);
});

test("matchingGroups finds text in the full line and in the stack trace, not case-sensitive", () => {
  const ids = (query: string) => matchingGroups(groupLines(trace), query).map((group) => group.line.id);

  expect(ids("job failed")).toEqual([1]);
  expect(ids("ERROR:")).toEqual([1]);
  expect(ids("RUN")).toEqual([1, 4]);
  expect(ids("nothing")).toEqual([]);
  expect(ids("")).toEqual([]);
});

test("matchingGroups finds the short fields as the row shows them", () => {
  const groups = groupLines([logLine({ text: '{"msg":"job done","ms":53}', summary: "ms=53" })]);

  expect(matchingGroups(groups, "MS=53")).toHaveLength(1);
  expect(matchingGroups(groups, '"ms":53')).toHaveLength(1);
  expect(matchingGroups(groups, "ms=54")).toHaveLength(0);
});

test("hasMatch of an empty query is false", () => {
  expect(hasMatch("Text", "tex")).toBe(true);
  expect(hasMatch("Text", "")).toBe(false);
});

test("highlight marks each match, not case-sensitive", () => {
  expect(highlight("Get a get", "GET")).toEqual([
    { text: "Get", match: true },
    { text: " a ", match: false },
    { text: "get", match: true },
  ]);
});

test("highlight with no match or no query gives the text", () => {
  expect(highlight("plain", "x")).toEqual([{ text: "plain", match: false }]);
  expect(highlight("plain", "")).toEqual([{ text: "plain", match: false }]);
});

test("prependLines puts the older lines before the lines, with ids that go up", () => {
  const record = logRecord({ text: "old" });

  const lines = prependLines([line(0), line(1)], [record, record, record]);

  expect(lines.map((item) => item.id)).toEqual([-3, -2, -1, 0, 1]);
  expect(prependLines([], [record])[0]?.id).toBe(-1);
});

test.each([
  ["2026-01-01T00:00:02.000001Z", "2026-01-01T00:00:02Z", true],
  ["2026-01-01T00:00:02Z", "2026-01-01T00:00:01.999999Z", true],
  ["2026-01-01T00:00:02.123457Z", "2026-01-01T00:00:02.123456Z", true],
  ["2026-01-01T00:00:02Z", "2026-01-01T00:00:02Z", false],
  ["2026-01-01T00:00:02Z", "2026-01-01T00:00:02.5Z", false],
])("%s after %s is %s", (a, b, expected) => {
  expect(isAfter(a, b)).toBe(expected);
});

test("countAfter counts the records with a higher id", () => {
  const groups = groupLines([line(-1), line(0), line(1), line(5)]);

  expect(countAfter(groups, -2)).toBe(4);
  expect(countAfter(groups, 1)).toBe(1);
  expect(countAfter(groups, 5)).toBe(0);
  expect(countAfter([], 0)).toBe(0);
});

test("hiddenMatch tells which closed part of a record has the match", () => {
  const trace = logRecord({ text: "at main.py", continues: true });
  const group = {
    line: { ...logRecord({ text: "INFO started port=80", message: "started", summary: "port=80" }), id: 0 },
    more: [{ ...trace, id: 1 }],
  };

  expect(hiddenMatch(group, "main.py")).toBe("trace");
  expect(hiddenMatch(group, "started")).toBeNull();
  expect(hiddenMatch(group, "port")).toBeNull();
  expect(hiddenMatch(group, "INFO")).toBe("details");
  expect(hiddenMatch(group, "other")).toBeNull();
});
