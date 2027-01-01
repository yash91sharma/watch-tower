// Log lines in the browser: parse the SSE data, keep a buffer with a size limit, and group,
// count and search the lines. The API gives the level and says which lines belong together.

import type { LogRecord } from "@/api/types";

/** A log line with an id for the list key. The ids go up. */
export type LogLine = LogRecord & { id: number };

/** A record with the lines that continue it, for example a stack trace. */
export interface LogGroup {
  line: LogLine;
  more: LogLine[];
}

export type LevelGroup = LogRecord["group"];

/** The levels in the order of the legend. The name is the label. */
export const LEVEL_GROUPS: LevelGroup[] = ["Error", "Warning", "Info", "Debug", "Other"];

/** The buffer keeps the newest lines only. */
export const MAX_LINES = 10_000;
// A full buffer drops this many lines at once. So the rows do not change their stripe and
// their position with each new line.
const DROP_LINES = 1_000;
/** The API gives max this many older lines. */
export const OLDER_LINES = 500;

export function parseLine(data: string, id: number): LogLine {
  return { ...(JSON.parse(data) as LogRecord), id };
}

export function appendLines(lines: LogLine[], newLines: LogLine[]): LogLine[] {
  const all = lines.concat(newLines);
  return all.length > MAX_LINES ? all.slice(DROP_LINES - MAX_LINES) : all;
}

/** Put older lines before the lines. Their ids go down from the first id, so that all ids go up. */
export function prependLines(lines: LogLine[], older: LogRecord[]): LogLine[] {
  const firstId = (lines[0]?.id ?? 0) - older.length;
  return [...older.map((record, index) => ({ ...record, id: firstId + index })), ...lines];
}

/** True if the API time `a` is after `b`. JavaScript dates have no microseconds, so this compares the text. */
export function isAfter(a: string, b: string): boolean {
  const key = (iso: string) => {
    const [seconds = "", fraction = ""] = iso.replace("Z", "").split(".");
    return `${seconds}.${fraction.padEnd(6, "0")}`;
  };
  return key(a) > key(b);
}

/**
 * The lines as records. A line continues the last record of its stream: the lines of stdout and
 * stderr can mix. A line that continues a line that is not loaded is its own record.
 */
export function groupLines(lines: LogLine[]): LogGroup[] {
  const groups: LogGroup[] = [];
  const last: Partial<Record<LogLine["stream"], LogGroup>> = {};
  for (const line of lines) {
    const parent = last[line.stream];
    if (line.continues && parent) {
      parent.more.push(line);
      continue;
    }
    const group = { line, more: [] };
    last[line.stream] = group;
    groups.push(group);
  }
  return groups;
}

/** The number of records of each level. */
export function countLevels(groups: LogGroup[]): Record<LevelGroup, number> {
  const counts = { Error: 0, Warning: 0, Info: 0, Debug: 0, Other: 0 };
  for (const { line } of groups) counts[line.group] += 1;
  return counts;
}

/** True if the text has the query. Not case-sensitive. An empty query matches no text. */
export function hasMatch(text: string, query: string): boolean {
  return query !== "" && text.toLowerCase().includes(query.toLowerCase());
}

/** The records with the query in one of their full lines, or in the short fields that the row shows. */
export function matchingGroups(groups: LogGroup[], query: string): LogGroup[] {
  if (!query) return [];
  return groups.filter(
    ({ line, more }) =>
      hasMatch(line.text, query) || hasMatch(line.summary, query) || more.some((part) => hasMatch(part.text, query)),
  );
}

/** The text in parts, with each match of the query marked. Not case-sensitive. */
export function highlight(text: string, query: string): { text: string; match: boolean }[] {
  const needle = query.toLowerCase();
  if (!needle) return [{ text, match: false }];
  const lower = text.toLowerCase();
  const parts: { text: string; match: boolean }[] = [];
  let start = 0;
  for (let at = lower.indexOf(needle); at !== -1; at = lower.indexOf(needle, start)) {
    if (at > start) parts.push({ text: text.slice(start, at), match: false });
    parts.push({ text: text.slice(at, at + needle.length), match: true });
    start = at + needle.length;
  }
  if (start < text.length || parts.length === 0) parts.push({ text: text.slice(start), match: false });
  return parts;
}

/** Count the records with an id above `id` in O(log N) because line ids always go up. */
export function countAfter(groups: LogGroup[], id: number): number {
  let low = 0;
  let high = groups.length;
  while (low < high) {
    const mid = (low + high) >>> 1;
    const group = groups[mid];
    if (group !== undefined && group.line.id <= id) low = mid + 1;
    else high = mid;
  }
  return groups.length - low;
}

/** The closed part of a record that has the match: the stack trace, or the details (the original line). */
export function hiddenMatch({ line, more }: LogGroup, query: string): "trace" | "details" | null {
  if (more.some((part) => hasMatch(part.text, query))) return "trace";
  if (hasMatch(line.message, query) || hasMatch(line.summary, query)) return null;
  return hasMatch(line.text, query) ? "details" : null;
}
