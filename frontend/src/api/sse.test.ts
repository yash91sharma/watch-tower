import { http, HttpResponse } from "msw";
import { afterEach, expect, test, vi } from "vitest";

import { onUnauthorized } from "@/api/client";
import { connectSse } from "@/api/sse";
import { clearTabToken, setTabToken } from "@/api/tabToken";
import { server } from "@/test/server";

afterEach(() => {
  clearTabToken();
  onUnauthorized(() => undefined);
});

test("connectSse sends Bearer header, parses named and default events, and ignores comments", async () => {
  setTabToken("sse-tok");
  let seenAuth: string | null = null;
  const encoder = new TextEncoder();
  server.use(
    http.get("*/api/stream", ({ request }) => {
      seenAuth = request.headers.get("authorization");
      const body = new ReadableStream<Uint8Array>({
        start(controller) {
          controller.enqueue(encoder.encode(": keep-alive\n\n"));
          controller.enqueue(encoder.encode("event: docker\ndata: {\"connected\":true}\n\n"));
          controller.enqueue(encoder.encode("data: line 1\ndata: line 2\n\n"));
          controller.close();
        },
      });
      return new HttpResponse(body, { headers: { "Content-Type": "text/event-stream" } });
    }),
  );

  const opened = vi.fn();
  const events: [string, string][] = [];
  const errored = vi.fn();
  connectSse("/api/stream", {
    onOpen: opened,
    onEvent: (event, data) => events.push([event, data]),
    onError: errored,
  });

  await vi.waitFor(() => {
    expect(errored).toHaveBeenCalledWith(null);
  });
  expect(seenAuth).toBe("Bearer sse-tok");
  expect(opened).toHaveBeenCalledTimes(1);
  expect(events).toEqual([
    ["docker", '{"connected":true}'],
    ["message", "line 1\nline 2"],
  ]);
});

test("connectSse triggers onUnauthorized on 401 and reports status on 404", async () => {
  const unauthorized = vi.fn();
  onUnauthorized(unauthorized);
  server.use(http.get("*/api/stream", () => new HttpResponse(null, { status: 401 })));
  const errored = vi.fn();
  connectSse("/api/stream", { onEvent: () => undefined, onError: errored });

  await vi.waitFor(() => {
    expect(errored).toHaveBeenCalledWith(401);
  });
  expect(unauthorized).toHaveBeenCalledTimes(1);

  server.use(http.get("*/api/stream", () => new HttpResponse(null, { status: 404 })));
  const notFound = vi.fn();
  connectSse("/api/stream", { onEvent: () => undefined, onError: notFound });
  await vi.waitFor(() => {
    expect(notFound).toHaveBeenCalledWith(404);
  });
});

test("connectSse close aborts cleanly without reporting error", async () => {
  const encoder = new TextEncoder();
  server.use(
    http.get("*/api/stream", () => {
      const body = new ReadableStream<Uint8Array>({
        start(controller) {
          controller.enqueue(encoder.encode(": open\n\n"));
        },
      });
      return new HttpResponse(body, { headers: { "Content-Type": "text/event-stream" } });
    }),
  );
  const opened = vi.fn();
  const errored = vi.fn();
  const conn = connectSse("/api/stream", {
    onOpen: opened,
    onEvent: () => undefined,
    onError: errored,
  });

  await vi.waitFor(() => {
    expect(opened).toHaveBeenCalledTimes(1);
  });
  conn.close();
  await Promise.resolve();
  expect(errored).not.toHaveBeenCalled();
});

test("connectSse handles network errors, CRLF lines, no-space fields and trailing buffer", async () => {
  server.use(http.get("*/api/stream", () => HttpResponse.error()));
  const netErr = vi.fn();
  connectSse("/api/stream", { onEvent: () => undefined, onError: netErr });
  await vi.waitFor(() => {
    expect(netErr).toHaveBeenCalledWith(null);
  });

  const encoder = new TextEncoder();
  server.use(
    http.get("*/api/stream", () => {
      const body = new ReadableStream<Uint8Array>({
        start(controller) {
          controller.enqueue(encoder.encode("ignored\r\nid: 1\r\nevent:ping\r\ndata:ok\r\n\r\ndata:tail"));
          controller.close();
        },
      });
      return new HttpResponse(body, { headers: { "Content-Type": "text/event-stream" } });
    }),
  );
  const events: [string, string][] = [];
  const done = vi.fn();
  connectSse("/api/stream", { onEvent: (e, d) => events.push([e, d]), onError: done });
  await vi.waitFor(() => {
    expect(done).toHaveBeenCalledWith(null);
  });
  expect(events).toEqual([
    ["ping", "ok"],
    ["message", "tail"],
  ]);

  server.use(
    http.get("*/api/stream", () => {
      const body = new ReadableStream<Uint8Array>({
        start(controller) {
          controller.enqueue(encoder.encode(": open\n\n"));
          controller.error(new Error("boom"));
        },
      });
      return new HttpResponse(body, { headers: { "Content-Type": "text/event-stream" } });
    }),
  );
  const readErr = vi.fn();
  connectSse("/api/stream", { onEvent: () => undefined, onError: readErr });
  await vi.waitFor(() => {
    expect(readErr).toHaveBeenCalledWith(null);
  });
});

test("an event that the caller cannot read ends the connection, so that it does not stay open", async () => {
  let signal: AbortSignal | undefined;
  server.use(
    http.get("*/api/stream", ({ request }) => {
      signal = request.signal;
      const body = new ReadableStream<Uint8Array>({
        start(controller) {
          controller.enqueue(new TextEncoder().encode("data: not JSON\n\n"));
        },
      });
      return new HttpResponse(body, { headers: { "Content-Type": "text/event-stream" } });
    }),
  );
  const errored = vi.fn();
  connectSse("/api/stream", { onEvent: (_, data) => void JSON.parse(data), onError: errored });

  await vi.waitFor(() => {
    expect(errored).toHaveBeenCalledWith(null);
  });
  expect(signal?.aborted).toBe(true);
});
