// Fetch-based Server-Sent Events (SSE) client.
// Unlike EventSource, fetch sends the per-tab Authorization Bearer header and exposes HTTP status codes.
import { triggerUnauthorized } from "@/api/client";
import { authHeaders } from "@/api/tabToken";

interface SseOptions {
  onOpen?: () => void;
  onEvent: (event: string, data: string) => void;
  onError?: (status: number | null) => void;
}

export interface SseConnection {
  close: () => void;
}

/** Parses the text of an SSE stream. The chunks can split a line. */
function createSseParser(onEvent: SseOptions["onEvent"]) {
  let buffer = "";
  let event = "";
  let data: string[] = [];

  function dispatch(): void {
    if (data.length > 0) onEvent(event || "message", data.join("\n"));
    event = "";
    data = [];
  }

  function readLine(rawLine: string): void {
    const line = rawLine.endsWith("\r") ? rawLine.slice(0, -1) : rawLine;
    if (line === "") {
      dispatch();
      return;
    }
    // Comments (": open") and other fields (id, retry) do not match.
    const [, field, value = ""] = /^(event|data): ?([^]*)$/.exec(line) ?? [];
    if (field === "event") event = value;
    else if (field === "data") data.push(value);
  }

  return {
    push(chunk: string): void {
      const lines = (buffer + chunk).split("\n");
      buffer = lines.pop() ?? "";
      lines.forEach(readLine);
    },
    /** The stream ended: read a last line that has no line end. */
    end(): void {
      readLine(buffer);
      dispatch();
    },
  };
}

/** Open an authenticated SSE stream using fetch() and ReadableStream. */
export function connectSse(url: string, options: SseOptions): SseConnection {
  const controller = new AbortController();

  /** Report the end of the stream. A stream that `close` stopped reports nothing. */
  function reportLost(): void {
    if (!controller.signal.aborted) options.onError?.(null);
  }

  async function run(): Promise<void> {
    let response: Response;
    try {
      response = await globalThis.fetch(url, {
        credentials: "same-origin",
        headers: { Accept: "text/event-stream", ...authHeaders() },
        signal: controller.signal,
      });
    } catch {
      reportLost();
      return;
    }

    if (response.status === 401) triggerUnauthorized();
    if (!response.ok || !response.body) {
      options.onError?.(response.status);
      return;
    }

    options.onOpen?.();
    const parser = createSseParser(options.onEvent);
    const decoder = new TextDecoder();
    const reader = response.body.getReader();
    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        parser.push(decoder.decode(value, { stream: true }));
      }
      parser.push(decoder.decode());
      parser.end();
    } catch {
      // The connection dropped, or the caller cannot read an event. The caller connects again.
    }
    reportLost();
    // Close a connection that is still open after an event that the caller cannot read.
    controller.abort();
  }

  void run();
  return {
    close: () => {
      controller.abort();
    },
  };
}
