// The log SSE of a container, as a buffer of lines. New lines go into the buffer once
// per animation frame, so that a fast log does not render for each line.
import { useEffect, useState } from "react";

import { appendLines, type LogLine, parseLine } from "@/lib/logs";

const STOPPED = "The log stream stopped. Reload the page to try again.";

export function useLogStream(name: string, tail: number): { lines: LogLine[]; error: string | null } {
  const streamKey = `${name}:${String(tail)}`;
  const [state, setState] = useState<{ key: string; lines: LogLine[]; error: string | null }>({
    key: streamKey,
    lines: [],
    error: null,
  });

  useEffect(() => {
    const source = new EventSource(`/api/containers/${encodeURIComponent(name)}/logs?tail=${String(tail)}`);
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
        error: current.key === streamKey ? current.error : null,
      }));
    }

    // The browser connects again after a network error, and WT sends the tail again.
    // So start with an empty buffer on each open: no duplicate lines.
    source.addEventListener("open", () => {
      pending = [];
      setState({ key: streamKey, lines: [], error: null });
    });
    source.addEventListener("message", (event: MessageEvent<string>) => {
      pending.push(parseLine(event.data, nextId++));
      frame ??= requestAnimationFrame(flush);
    });
    // WT sends an "error" event with a text (for example, Docker is not connected).
    // A connection error has no data: the browser connects again. After an HTTP error
    // (for example a 404 when the container is gone), the browser closes the stream.
    source.addEventListener("error", (event: Event) => {
      if (event instanceof MessageEvent && typeof event.data === "string") {
        const message = JSON.parse(event.data) as string;
        setState((current) => ({
          key: streamKey,
          lines: current.key === streamKey ? current.lines : [],
          error: message,
        }));
      } else if (source.readyState === EventSource.CLOSED) {
        setState((current) => ({
          key: streamKey,
          lines: current.key === streamKey ? current.lines : [],
          error: STOPPED,
        }));
      }
    });

    return () => {
      source.close();
      if (frame !== null) cancelAnimationFrame(frame);
    };
  }, [name, tail, streamKey]);

  return state.key === streamKey ? { lines: state.lines, error: state.error } : { lines: [], error: null };
}
