// Times come from the API in UTC. The UI shows them in the browser time zone.

export function formatTime(iso: string | null | undefined): string {
  if (!iso) return "-";
  return new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

// The UI text is English, so the relative text is English too.
const relative = new Intl.RelativeTimeFormat("en", { numeric: "always" });
const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

/** How long ago the time was, for example "5 minutes ago". After 7 days, the date. */
export function formatAgo(iso: string, now: number): string {
  const age = now - Date.parse(iso);
  if (age < MINUTE) return "just now";
  if (age < HOUR) return relative.format(-Math.floor(age / MINUTE), "minute");
  if (age < DAY) return relative.format(-Math.floor(age / HOUR), "hour");
  if (age < 7 * DAY) return relative.format(-Math.floor(age / DAY), "day");
  return formatTime(iso);
}

/** The date and the time of an event of the last 30 days, and how long ago it was: "Dec 26, 2:56 AM (2 days ago)". */
export function formatEventTime(iso: string, now: number): string {
  const time = new Date(iso).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
  // After 7 days, formatAgo gives the date again.
  return now - Date.parse(iso) < 7 * DAY ? `${time} (${formatAgo(iso, now)})` : time;
}

const logTime = new Intl.DateTimeFormat("en", { hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" });
const logDate = new Intl.DateTimeFormat("en", { month: "short", day: "2-digit" });

/** True if the time is on this day in the browser time zone. */
export function isToday(iso: string): boolean {
  return new Date(iso).toDateString() === new Date().toDateString();
}

/** The time of a log line: "14:07:34". With the date if it is not from today: "Dec 23 14:07:34". */
export function formatLogTime(iso: string | null): string {
  if (!iso) return "-";
  const time = logTime.format(new Date(iso));
  return isToday(iso) ? time : `${logDate.format(new Date(iso))} ${time}`;
}

const fullTime = new Intl.DateTimeFormat("en", {
  year: "numeric",
  month: "short",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  fractionalSecondDigits: 3,
  hourCycle: "h23",
  timeZoneName: "short",
});

/** The time with the date, the milliseconds and the time zone: "Dec 23, 2026, 14:07:34.123 UTC". */
export function formatFullTime(iso: string | null): string {
  return iso ? fullTime.format(new Date(iso)) : "-";
}
