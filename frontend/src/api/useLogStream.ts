// The log of a container as a buffer of lines: the live lines from the SSE, and older lines on
// request. New lines go into the buffer in batches, so that a fast log does not render for each line.
import { useEffect, useState } from "react";

import { api, unwrap } from "@/api/client";
import { connectSse, type SseConnection } from "@/api/sse";
import { appendLines, isAfter, type LogLine, MAX_LINES, OLDER_LINES, parseLine, prependLines } from "@/lib/logs";

const STOPPED = "The log stream stopped.";
const RETRY_MS = 3000;
/** The time between two batches of new lines. The first batch does not wait. */
const BATCH_MS = 100;
const TAIL = 500;

/** A time window: only the lines from `since` to `until`, with no follow and no older lines. */
interface LogWindow {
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
  /** Connects again after an error. null: the stream did not stop. */
  retry: (() => void) | null;
  start: LogStart;
  /** The stream of a time window ended: no more lines come. */
  ended: boolean;
}

function emptyState(key: string): State {
  return { key, lines: [], error: null, retry: null, start: "more", ended: false };
}

export function useLogStream(
  name: string,
  range: LogWindow | null = null,
): Omit<State, "key"> & { loadOlder: () => void } {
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
    let pending: LogLine[] = [];
    let batch: ReturnType<typeof setTimeout> | undefined;
    let batchDelay = 0;
    let nextId = 0;
    // The time of the newest line. A reconnect continues after it.
    let newest: string | null = null;

    function flush() {
      const added = pending;
      pending = [];
      batch = undefined;
      batchDelay = BATCH_MS;
      update(({ lines, start }) => {
        const all = appendLines(lines, added);
        const dropped = all.length < lines.length + added.length;
        return { lines: all, start: dropped && start === "end" ? "more" : start };
      });
    }

    /** Show the lines that wait for their batch now. */
    function flushNow() {
      if (batch === undefined) return;
      clearTimeout(batch);
      flush();
    }

    /** Show the last lines and the error. Only the user can connect again. */
    function stop(error: string) {
      flushNow();
      stopped = true;
      const again = () => {
        stopped = false;
        update(() => ({ error: null, retry: null }));
        connect();
      };
      update(() => ({ error, retry: again }));
    }

    function connect() {
      const resumeAfter = newest;
      let opened = false;
      // A time window always reads the same lines. The lines that the page has are skipped below.
      const params = resumeAfter === null || isWindow ? query : `tail=${String(MAX_LINES)}&since=${encodeURIComponent(resumeAfter)}`;
      conn = connectSse(`/api/containers/${encodeURIComponent(name)}/logs?${params}`, {
        onOpen: () => {
          opened = true;
        },
        onEvent: (event, data) => {
          if (event === "error") {
            conn?.close();
            conn = null;
            stop(JSON.parse(data) as string);
            return;
          }
          const line = parseLine(data, nextId);
          // `since` gives the newest line again.
          if (resumeAfter !== null && line.time !== null && !isAfter(line.time, resumeAfter)) return;
          nextId += 1;
          newest = line.time ?? newest;
          pending.push(line);
          batch ??= setTimeout(flush, batchDelay);
        },
        onError: (status) => {
          conn = null;
          if (stopped || status === 401) return;
          if (isWindow && opened) {
            // A window has all of its lines when its stream ends. Show the last ones together with the end.
            flushNow();
            update(() => ({ ended: true }));
            return;
          }
          if (status !== null && status >= 400 && status < 500) {
            stop(STOPPED);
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
      clearTimeout(batch);
      conn?.close();
    };
  }, [name, query, isWindow, streamKey]);

  const { lines, error, retry, ended } = state;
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

  return { lines, error, retry, start, ended, loadOlder: () => void loadOlder() };
}
