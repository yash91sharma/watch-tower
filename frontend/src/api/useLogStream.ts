// The log SSE of a container, as a buffer of lines. New lines go into the buffer once
// per animation frame, so that a fast log does not render for each line.
import { useEffect, useState } from "react";

import { connectSse, type SseConnection } from "@/api/sse";
import { appendLines, type LogLine, parseLine } from "@/lib/logs";

const STOPPED = "The log stream stopped. Reload the page to try again.";
const RETRY_MS = 3000;

export function useLogStream(name: string, tail: number): { lines: LogLine[]; error: string | null } {
  const streamKey = `${name}:${String(tail)}`;
  const [state, setState] = useState<{ key: string; lines: LogLine[]; error: string | null }>({
    key: streamKey,
    lines: [],
    error: null,
  });

  useEffect(() => {
    const url = `/api/containers/${encodeURIComponent(name)}/logs?tail=${String(tail)}`;
    let conn: SseConnection | null = null;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;
    let pending: LogLine[] = [];
    let frame: number | null = null;
    let nextId = 0;

    function flush() {
      const batch = pending;
      pending = [];
      frame = null;
      setState((current) => ({
        key: streamKey,
        lines: appendLines(current.key === streamKey ? current.lines : [], batch),
        error: null,
      }));
    }

    function connect() {
      conn = connectSse(url, {
        // Reconnect sends the tail again: start with an empty buffer so there are no duplicate lines.
        onOpen: () => {
          pending = [];
          setState({ key: streamKey, lines: [], error: null });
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
  }, [name, tail, streamKey]);

  return state.key === streamKey ? { lines: state.lines, error: state.error } : { lines: [], error: null };
}
