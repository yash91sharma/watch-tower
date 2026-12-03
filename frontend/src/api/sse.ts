// Fetch-based Server-Sent Events (SSE) client.
// Unlike EventSource, fetch sends the per-tab Authorization Bearer header and exposes HTTP status codes.
import { triggerUnauthorized } from "@/api/client";
import { authHeaders } from "@/lib/sessionLock";

export interface SseOptions {
  onOpen?: () => void;
  onEvent: (event: string, data: string) => void;
  onError?: (status: number | null) => void;
}

export interface SseConnection {
  close: () => void;
}

/** Open an authenticated SSE stream using fetch() and ReadableStream. */
export function connectSse(url: string, options: SseOptions): SseConnection {
  const controller = new AbortController();

  async function run(): Promise<void> {
    const isAborted = () => controller.signal.aborted;
    let response: Response;
    try {
      response = await globalThis.fetch(url, {
        credentials: "same-origin",
        headers: { Accept: "text/event-stream", ...authHeaders() },
        signal: controller.signal,
      });
    } catch {
      if (!isAborted()) options.onError?.(null);
      return;
    }

    if (response.status === 401) {
      triggerUnauthorized();
      options.onError?.(401);
      return;
    }
    if (!response.ok || !response.body) {
      options.onError?.(response.status);
      return;
    }

    options.onOpen?.();

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let eventName = "";
    let dataLines: string[] = [];

    function dispatch(): void {
      if (dataLines.length > 0) {
        options.onEvent(eventName || "message", dataLines.join("\n"));
      }
      eventName = "";
      dataLines = [];
    }

    function processLine(rawLine: string): void {
      const line = rawLine.endsWith("\r") ? rawLine.slice(0, -1) : rawLine;
      if (line === "") {
        dispatch();
        return;
      }
      if (line.startsWith(":")) return;
      const colon = line.indexOf(":");
      if (colon === -1) return;
      const field = line.slice(0, colon);
      const rawValue = line.slice(colon + 1);
      const value = rawValue.startsWith(" ") ? rawValue.slice(1) : rawValue;
      if (field === "event") {
        eventName = value;
      } else if (field === "data") {
        dataLines.push(value);
      }
    }

    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split("\n");
        buffer = lines.pop() ?? "";
        for (const line of lines) {
          processLine(line);
        }
      }
      buffer += decoder.decode();
      if (buffer.length > 0) processLine(buffer);
      dispatch();
      if (!isAborted()) options.onError?.(null);
    } catch {
      if (!isAborted()) options.onError?.(null);
    } finally {
      reader.releaseLock();
    }
  }

  void run();
  return {
    close: () => {
      controller.abort();
    },
  };
}
