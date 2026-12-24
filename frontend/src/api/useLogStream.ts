// The log SSE of a container, as a buffer of lines. New lines go into the buffer once
// per animation frame, so that a fast log does not render for each line.
import { useEffect, useState } from "react";

import { connectSse, type SseConnection } from "@/api/sse";
import { appendLines, type LogLine, parseLine } from "@/lib/logs";

const STOPPED = "The log stream stopped. Reload the page to try again.";
const RETRY_MS = 3000;

/** A time window: only the lines from `since` to `until`, with no follow. */
export interface LogWindow {
  since: string;
  until: string;
}

export function useLogStream(
  name: string,
  tail: number,
  range: LogWindow | null = null,
): { lines: LogLine[]; error: string | null } {
  const query = range
    ? `tail=${String(tail)}&follow=false&since=${encodeURIComponent(range.since)}&until=${encodeURIComponent(range.until)}`
    : `tail=${String(tail)}`;
  const streamKey = `${name}:${query}`;
  const [state, setState] = useState<{ key: string; lines: LogLine[]; error: string | null }>({
    key: streamKey,
    lines: [],
    error: null,
  });

  useEffect(() => {
    const url = `/api/containers/${encodeURIComponent(name)}/logs?${query}`;
    let conn: SseConnection | null = null;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;
    let pending: LogLine[] = [];
    let frame: number | null = null;
    let nextId = 0;
    // True from a (re)connect until its first batch: that batch replaces the old lines.
    let replace = false;

    function flush() {
      const batch = pending;
      pending = [];
      frame = null;
      if (batch.length === 0) return;
      // The first batch of each stream replaces: so the lines of another container or tail size go too.
      const keep = !replace;
      replace = false;
      setState((current) => ({
        key: streamKey,
        lines: appendLines(keep ? current.lines : [], batch),
        error: null,
      }));
    }

    function connect() {
      conn = connectSse(url, {
        // A reconnect sends the tail again. Keep the old lines until the new tail comes, then replace
        // them: no duplicate lines, and no empty log between the two streams.
        onOpen: () => {
          pending = [];
          replace = true;
        },
        onEvent: (event, data) => {
          if (event === "error") {
            const message = JSON.parse(data) as string;
            conn?.close();
            conn = null;
            stopped = true;
            setState((current) => ({
              key: streamKey,
              lines: current.key === streamKey ? current.lines : [],
              error: message,
            }));
            return;
          }
          pending.push(parseLine(data, nextId++));
          frame ??= requestAnimationFrame(flush);
        },
        onError: (status) => {
          conn = null;
          if (stopped || status === 401) return;
          if (status !== null && status >= 400 && status < 500) {
            setState((current) => ({
              key: streamKey,
              lines: current.key === streamKey ? current.lines : [],
              error: STOPPED,
            }));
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
  }, [name, query, streamKey]);

  return state.key === streamKey ? { lines: state.lines, error: state.error } : { lines: [], error: null };
}
