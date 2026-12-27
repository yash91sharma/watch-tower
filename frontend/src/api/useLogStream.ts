// The log of a container as a buffer of lines: the live lines from the SSE, and older lines on
// request. New lines go into the buffer once per animation frame, so that a fast log does not
// render for each line.
import { useEffect, useState } from "react";

import { api, unwrap } from "@/api/client";
import { connectSse, type SseConnection } from "@/api/sse";
import { appendLines, isAfter, type LogLine, MAX_LINES, OLDER_LINES, parseLine, prependLines } from "@/lib/logs";

const STOPPED = "The log stream stopped. Reload the page to try again.";
const RETRY_MS = 3000;
const TAIL = 500;

/** A time window: only the lines from `since` to `until`, with no follow and no older lines. */
export interface LogWindow {
  since: string;
  until: string;
}

/**
 * What is above the first line. more: older lines can come. end: the start of the log.
 * full: the buffer has no room for more lines.
 */
export type LogStart = "more" | "loading" | "failed" | "end" | "full";

interface State {
  key: string;
  lines: LogLine[];
  error: string | null;
  start: LogStart;
  /** The stream of a time window ended: no more lines come. */
  ended: boolean;
}

function emptyState(key: string): State {
  return { key, lines: [], error: null, start: "more", ended: false };
}

export function useLogStream(
  name: string,
  range: LogWindow | null = null,
): { lines: LogLine[]; error: string | null; start: LogStart; ended: boolean; loadOlder: () => void } {
  const query = range
    ? `tail=${String(MAX_LINES)}&follow=false&since=${encodeURIComponent(range.since)}&until=${encodeURIComponent(range.until)}`
    : `tail=${String(TAIL)}`;
  const isWindow = range !== null;
  const streamKey = `${name}:${query}`;
  const [saved, setState] = useState(() => emptyState(streamKey));
  // The state of another container or window is not for this stream.
  const state = saved.key === streamKey ? saved : emptyState(streamKey);

  useEffect(() => {
    /** Change the state of this stream. */
    function update(change: (current: State) => Partial<State>) {
      setState((saved) => {
        const current = saved.key === streamKey ? saved : emptyState(streamKey);
        return { ...current, ...change(current) };
      });
    }

    let conn: SseConnection | null = null;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;
    let opened = false;
    let pending: LogLine[] = [];
    let frame: number | null = null;
    let nextId = 0;
    // The time of the newest line. A reconnect continues after it.
    let newest: string | null = null;

    function flush() {
      const batch = pending;
      pending = [];
      frame = null;
      update(({ lines, start }) => {
        const all = appendLines(lines, batch);
        const dropped = all.length < lines.length + batch.length;
        return { lines: all, error: null, start: dropped && start === "end" ? "more" : start };
      });
    }

    function connect() {
      const resumeAfter = newest;
      const params = resumeAfter === null ? query : `tail=${String(MAX_LINES)}&since=${encodeURIComponent(resumeAfter)}`;
      conn = connectSse(`/api/containers/${encodeURIComponent(name)}/logs?${params}`, {
        onOpen: () => {
          opened = true;
        },
        onEvent: (event, data) => {
          if (event === "error") {
            conn?.close();
            conn = null;
            stopped = true;
            const error = JSON.parse(data) as string;
            update(() => ({ error }));
            return;
          }
          const line = parseLine(data, nextId);
          // `since` gives the newest line again.
          if (resumeAfter !== null && line.time !== null && !isAfter(line.time, resumeAfter)) return;
          nextId += 1;
          newest = line.time ?? newest;
          pending.push(line);
          frame ??= requestAnimationFrame(flush);
        },
        onError: (status) => {
          conn = null;
          if (stopped || status === 401) return;
          if (isWindow && opened) {
            // A window has all of its lines when its stream ends. Show the last ones together with the end.
            if (frame !== null) {
              cancelAnimationFrame(frame);
              flush();
            }
            update(() => ({ ended: true }));
            return;
          }
          if (status !== null && status >= 400 && status < 500) {
            update(() => ({ error: STOPPED }));
            return;
          }
          retry = setTimeout(connect, RETRY_MS);
        },
      });
    }

    connect();
    return () => {
      stopped = true;
      clearTimeout(retry);
      conn?.close();
      if (frame !== null) cancelAnimationFrame(frame);
    };
  }, [name, query, isWindow, streamKey]);

  const { lines, error, ended } = state;
  const start = state.start === "more" && lines.length > MAX_LINES - OLDER_LINES ? "full" : state.start;

  async function loadOlder() {
    const first = lines[0];
    if (!first?.time || isWindow || (start !== "more" && start !== "failed")) return;
    const before = first.time;
    // If the buffer dropped its first lines in the meantime, the older lines do not fit.
    const change = (next: (current: State) => Partial<State>) => {
      setState((current) => {
        if (current.key !== streamKey) return current;
        return { ...current, ...(current.lines[0]?.id === first.id ? next(current) : { start: "more" }) };
      });
    };
    change(() => ({ start: "loading" }));
    try {
      const older = unwrap(
        await api.GET("/api/containers/{name}/logs/older", { params: { path: { name }, query: { before } } }),
      );
      change((current) => ({ lines: prependLines(current.lines, older.records), start: older.more ? "more" : "end" }));
    } catch {
      change(() => ({ start: "failed" }));
    }
  }

  return { lines, error, start, ended, loadOlder: () => void loadOlder() };
}
