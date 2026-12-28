import { expect, test } from "vitest";

import { formatAgo, formatEventTime, formatFullTime, formatLogTime, formatTime, isToday } from "@/lib/time";

test("formatTime shows the time in the browser time zone", () => {
  const iso = "2026-01-01T12:30:00Z";

  expect(formatTime(iso)).toBe(new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }));
});

test("formatTime of null shows a dash", () => {
  expect(formatTime(null)).toBe("-");
});

const NOW = Date.parse("2026-11-21T12:00:00Z");
const before = (seconds: number) => new Date(NOW - seconds * 1000).toISOString();

test.each([
  [10, "just now"],
  [60, "1 minute ago"],
  [59 * 60, "59 minutes ago"],
  [3 * 3600, "3 hours ago"],
  [2 * 86400, "2 days ago"],
  [6 * 86400, "6 days ago"],
])("formatAgo of %i seconds ago is %s", (seconds, text) => {
  expect(formatAgo(before(seconds), NOW)).toBe(text);
});

const shortTime = (iso: string) =>
  new Date(iso).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });

test("formatEventTime shows the date, the time and how long ago it was", () => {
  const iso = before(2 * 86400);

  expect(formatEventTime(iso, NOW)).toBe(`${shortTime(iso)} (2 days ago)`);
});

test("formatEventTime of 7 days or more shows only the date and the time", () => {
  const iso = before(7 * 86400);

  expect(formatEventTime(iso, NOW)).toBe(shortTime(iso));
});

test("formatAgo of 7 days or more shows the date", () => {
  const iso = before(7 * 86400);

  expect(formatAgo(iso, NOW)).toBe(formatTime(iso));
});

test("the time of a log line from today has no date", () => {
  const now = new Date();

  expect(isToday(now.toISOString())).toBe(true);
  expect(formatLogTime(now.toISOString())).toBe(now.toTimeString().slice(0, 8));
});

test("the time of an older log line has the date", () => {
  // Local time, so that the date is the same in each time zone.
  const old = new Date(2026, 0, 2, 3, 4, 5).toISOString();

  expect(isToday(old)).toBe(false);
  expect(formatLogTime(old)).toBe("Jan 02 03:04:05");
  expect(formatLogTime(null)).toBe("-");
});

test("the full time of a log line has the date, the milliseconds and the time zone", () => {
  expect(formatFullTime(new Date(2026, 0, 2, 3, 4, 5, 67).toISOString())).toMatch(/^Jan 02, 2026, 03:04:05\.067 \S+$/);
  expect(formatFullTime(null)).toBe("-");
});
