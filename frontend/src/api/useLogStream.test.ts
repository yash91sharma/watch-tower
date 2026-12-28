import { act, renderHook, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { useLogStream } from "@/api/useLogStream";
import { logRecord } from "@/test/fixtures";
import { server } from "@/test/server";
import { FakeSse } from "@/test/sse";

let frames: FrameRequestCallback[] = [];

// Run the animation frame callbacks only when the test says so.
beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  frames = [];
  vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => frames.push(callback));
  vi.stubGlobal("cancelAnimationFrame", vi.fn());
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function runFrames() {
  act(() => {
    const now = frames;
    frames = [];
    for (const callback of now) callback(0);
  });
}

const at = (second: number) => `2026-11-02T06:00:${String(second).padStart(2, "0")}Z`;

function send(text: string, stream = "stdout", time: string | null = at(0)) {
  act(() => {
    FakeSse.last.emit("message", { time, stream, text });
  });
}

/** Wait for the batch of the lines, then show it. */
async function showBatch() {
  await waitFor(() => {
    expect(frames).toHaveLength(1);
  });
  runFrames();
}

/** The server closes the stream. The hook connects again after 3 s. */
async function reconnect() {
  const count = FakeSse.instances.length;
  act(() => {
    FakeSse.last.disconnect();
  });
  await act(() => vi.advanceTimersByTimeAsync(3000));
  await waitFor(() => {
    expect(FakeSse.instances).toHaveLength(count + 1);
  });
}

const texts = (lines: { text: string }[]) => lines.map((item) => item.text);

test("the hook opens the logs SSE with the tail size", async () => {
  renderHook(() => useLogStream("my app"));

  await waitFor(() => {
    expect(FakeSse.instances).toHaveLength(1);
  });
  expect(FakeSse.last.url).toBe("/api/containers/my%20app/logs?tail=500");
});

test("new lines are added once per animation frame", async () => {
  const { result } = renderHook(() => useLogStream("web"));
  await waitFor(() => {
    expect(FakeSse.instances).toHaveLength(1);
  });

  send("a");
  send("b");
  send("c", "stderr");
  await waitFor(() => {
    expect(frames).toHaveLength(1);
  });
  expect(result.current.lines).toEqual([]);

  runFrames();
  expect(texts(result.current.lines)).toEqual(["a", "b", "c"]);
  expect(result.current.lines[2]?.stream).toBe("stderr");
});

test("a reconnect continues after the newest line and keeps all lines", async () => {
  const { result } = renderHook(() => useLogStream("web"));
  await waitFor(() => {
    expect(FakeSse.instances).toHaveLength(1);
  });
  send("a", "stdout", at(1));
  send("b", "stdout", at(2));
  await showBatch();
  // This line waits for its frame when the stream ends.
  send("waits", "stdout", at(3));
  await waitFor(() => {
    expect(frames).toHaveLength(1);
  });

  await reconnect();
  expect(FakeSse.last.url).toBe(`/api/containers/web/logs?tail=10000&since=${encodeURIComponent(at(3))}`);
  // Docker gives the newest line again.
  send("waits", "stdout", at(3));
  send("new", "stdout", at(4));
  send("no time", "stdout", null);
  await act(() => vi.advanceTimersByTimeAsync(50));
  await showBatch();

  expect(texts(result.current.lines)).toEqual(["a", "b", "waits", "new", "no time"]);
  const ids = result.current.lines.map((line) => line.id);
  expect(ids).toEqual([0, 1, 2, 3, 4]);
});

test("a reconnect with no lines yet asks for the tail again", async () => {
  renderHook(() => useLogStream("web"));
  await waitFor(() => {
    expect(FakeSse.instances).toHaveLength(1);
  });

  await reconnect();

  expect(FakeSse.last.url).toBe("/api/containers/web/logs?tail=500");
});

test("a time window has no follow, no older lines and no reconnect", async () => {
  const range = { since: at(0), until: at(9) };
  const { result } = renderHook(() => useLogStream("web", range));
  await waitFor(() => {
    expect(FakeSse.instances).toHaveLength(1);
  });
  expect(FakeSse.last.url).toBe(
    `/api/containers/web/logs?tail=10000&follow=false&since=${encodeURIComponent(at(0))}&until=${encodeURIComponent(at(9))}`,
  );
  send("a");
  await showBatch();
  expect(result.current.ended).toBe(false);

  act(() => {
    FakeSse.last.disconnect();
    result.current.loadOlder();
  });
  await act(() => vi.advanceTimersByTimeAsync(6000));

  expect(result.current.ended).toBe(true);

  expect(FakeSse.instances).toHaveLength(1);
  expect(texts(result.current.lines)).toEqual(["a"]);
  expect(result.current.start).toBe("more");
});

const OLDER = "*/api/containers/web/logs/older";
const older = (text: string) => logRecord({ text, time: at(1) });

/** The hook with the line "live" of second 5. */
async function openLive() {
  const { result } = renderHook(() => useLogStream("web"));
  await waitFor(() => {
    expect(FakeSse.instances).toHaveLength(1);
  });
  send("live", "stdout", at(5));
  await showBatch();
  return result;
}

test("loadOlder puts the lines before the first line, until the start of the log", async () => {
  const asked: (string | null)[] = [];
  server.use(
    http.get(OLDER, ({ request }) => {
      asked.push(new URL(request.url).searchParams.get("before"));
      return HttpResponse.json({ records: [older(`old ${String(asked.length)}`)], more: asked.length < 2 });
    }),
  );
  const result = await openLive();
  expect(result.current.start).toBe("more");

  act(() => {
    result.current.loadOlder();
  });
  expect(result.current.start).toBe("loading");
  // Not two requests at the same time.
  act(() => {
    result.current.loadOlder();
  });
  await waitFor(() => {
    expect(result.current.start).toBe("more");
  });
  expect(texts(result.current.lines)).toEqual(["old 1", "live"]);
  act(() => {
    result.current.loadOlder();
  });
  await waitFor(() => {
    expect(result.current.start).toBe("end");
  });
  act(() => {
    result.current.loadOlder();
  });

  expect(texts(result.current.lines)).toEqual(["old 2", "old 1", "live"]);
  expect(asked).toEqual([at(5), at(1)]);
});

test("a failed load can be tried again", async () => {
  server.use(http.get(OLDER, () => HttpResponse.json({ error: "x", detail: "Docker is down" }, { status: 503 })));
  const result = await openLive();
  act(() => {
    result.current.loadOlder();
  });
  await waitFor(() => {
    expect(result.current.start).toBe("failed");
  });

  server.use(http.get(OLDER, () => HttpResponse.json({ records: [older("old")], more: false })));
  act(() => {
    result.current.loadOlder();
  });

  await waitFor(() => {
    expect(texts(result.current.lines)).toEqual(["old", "live"]);
  });
});

test("with no line, loadOlder does nothing", async () => {
  const { result } = renderHook(() => useLogStream("web"));
  await waitFor(() => {
    expect(FakeSse.instances).toHaveLength(1);
  });

  act(() => {
    result.current.loadOlder();
  });

  expect(result.current.start).toBe("more");
});

test("older lines of another container are not shown", async () => {
  let answer: () => void = () => undefined;
  const gate = new Promise<void>((resolve) => {
    answer = resolve;
  });
  server.use(
    http.get(OLDER, async () => {
      await gate;
      return HttpResponse.json({ records: [older("old")], more: true });
    }),
  );
  const { result, rerender } = renderHook(({ name }) => useLogStream(name), { initialProps: { name: "web" } });
  await waitFor(() => {
    expect(FakeSse.instances).toHaveLength(1);
  });
  send("live", "stdout", at(5));
  await showBatch();
  act(() => {
    result.current.loadOlder();
  });

  rerender({ name: "db" });
  await waitFor(() => {
    expect(FakeSse.instances).toHaveLength(2);
  });
  send("db line");
  await showBatch();
  answer();
  await act(() => vi.advanceTimersByTimeAsync(50));

  expect(texts(result.current.lines)).toEqual(["db line"]);
  expect(result.current.start).toBe("more");
});

test("a full buffer loads no older lines. When it drops lines, older lines can come again", async () => {
  let more = false;
  server.use(
    http.get(OLDER, () =>
      HttpResponse.json({ records: Array.from({ length: more ? 1 : 9_600 }, () => older("old")), more }),
    ),
  );
  const result = await openLive();
  act(() => {
    result.current.loadOlder();
  });
  await waitFor(() => {
    expect(result.current.start).toBe("end");
  });
  more = true;

  // 9,601 lines and 400 new ones: the buffer drops its oldest lines.
  for (let n = 0; n < 400; n += 1) FakeSse.last.emit("message", { time: at(6), stream: "stdout", text: "new" });
  await act(() => vi.advanceTimersByTimeAsync(100));
  await showBatch();

  expect(result.current.lines).toHaveLength(9_000);
  expect(result.current.start).toBe("more");
  act(() => {
    result.current.loadOlder();
  });
  await waitFor(() => {
    expect(result.current.lines).toHaveLength(9_001);
  });
});

test("the state is full when there is no room for the next older lines", async () => {
  server.use(
    http.get(OLDER, () => HttpResponse.json({ records: Array.from({ length: 9_600 }, () => older("old")), more: true })),
  );
  const result = await openLive();

  act(() => {
    result.current.loadOlder();
  });

  await waitFor(() => {
    expect(result.current.start).toBe("full");
  });
});

test("an error event as the first event of another container gives no old lines", async () => {
  const { result, rerender } = renderHook(({ name }) => useLogStream(name), { initialProps: { name: "web" } });
  await waitFor(() => {
    expect(FakeSse.instances).toHaveLength(1);
  });
  send("old line");
  await waitFor(() => {
    expect(frames).toHaveLength(1);
  });
  runFrames();

  rerender({ name: "db" });
  await waitFor(() => {
    expect(FakeSse.instances).toHaveLength(2);
  });
  act(() => {
    FakeSse.last.emit("error", "Docker is not connected");
  });

  await waitFor(() => {
    expect(result.current.error).toBe("Docker is not connected");
  });
  expect(result.current.lines).toEqual([]);
});

test("an error event from WT gives the error text", async () => {
  const { result } = renderHook(() => useLogStream("web"));
  await waitFor(() => {
    expect(FakeSse.instances).toHaveLength(1);
  });

  act(() => {
    FakeSse.last.emit("error", "Docker is not connected");
  });

  await waitFor(() => {
    expect(result.current.error).toBe("Docker is not connected");
  });
});

/** Stop the stream with an error event, then try again. */
async function stopAndRetry(result: { current: ReturnType<typeof useLogStream> }) {
  const count = FakeSse.instances.length;
  act(() => {
    FakeSse.last.emit("error", "Docker is not connected");
  });
  await waitFor(() => {
    expect(result.current.error).toBe("Docker is not connected");
  });
  // WT does not connect again by itself.
  await act(() => vi.advanceTimersByTimeAsync(6000));
  expect(FakeSse.instances).toHaveLength(count);

  act(() => {
    result.current.retry?.();
  });
  expect(result.current.retry).toBeNull();
  expect(result.current.error).toBeNull();
  await waitFor(() => {
    expect(FakeSse.instances).toHaveLength(count + 1);
  });
}

test("after an error, retry continues after the newest line and keeps all lines", async () => {
  const result = await openLive();

  await stopAndRetry(result);
  expect(FakeSse.last.url).toBe(`/api/containers/web/logs?tail=10000&since=${encodeURIComponent(at(5))}`);
  send("live", "stdout", at(5));
  send("new", "stdout", at(6));
  await act(() => vi.advanceTimersByTimeAsync(50));
  await showBatch();

  expect(texts(result.current.lines)).toEqual(["live", "new"]);
});

test("after an error in a time window, retry reads the same window again", async () => {
  const range = { since: at(0), until: at(9) };
  const { result } = renderHook(() => useLogStream("web", range));
  await waitFor(() => {
    expect(FakeSse.instances).toHaveLength(1);
  });
  const { url } = FakeSse.last;
  send("a", "stdout", at(1));
  await showBatch();

  await stopAndRetry(result);
  expect(FakeSse.last.url).toBe(url);
  send("a", "stdout", at(1));
  send("b", "stdout", at(2));
  await act(() => vi.advanceTimersByTimeAsync(50));
  await showBatch();

  expect(texts(result.current.lines)).toEqual(["a", "b"]);
});

test("an error keeps the lines that wait for their frame, and stays", async () => {
  const result = await openLive();
  expect(result.current.retry).toBeNull();

  send("last", "stdout", at(6));
  act(() => {
    FakeSse.last.emit("error", "Docker is not connected");
  });
  await waitFor(() => {
    expect(texts(result.current.lines)).toEqual(["live", "last"]);
  });
  runFrames();

  expect(result.current.error).toBe("Docker is not connected");
});

test("switching containers clears old lines before the new stream opens", async () => {
  const { result, rerender } = renderHook(({ name }) => useLogStream(name), { initialProps: { name: "web" } });
  await waitFor(() => {
    expect(FakeSse.instances).toHaveLength(1);
  });
  send("old line");
  await waitFor(() => {
    expect(frames).toHaveLength(1);
  });
  runFrames();
  expect(texts(result.current.lines)).toEqual(["old line"]);

  server.use(http.get("*/api/containers/db/logs", () => new HttpResponse(null, { status: 404 })));
  rerender({ name: "db" });
  expect(result.current.lines).toEqual([]);
  expect(result.current.error).toBeNull();

  await waitFor(() => {
    expect(result.current.error).toBe("The log stream stopped.");
  });
});

test("an HTTP 4xx error gives the stopped message and does not reconnect, while 401 stays silent", async () => {
  server.use(http.get("*/api/containers/web/logs", () => new HttpResponse(null, { status: 404 })));
  const { result, unmount } = renderHook(() => useLogStream("web"));

  await waitFor(() => {
    expect(result.current.error).toBe("The log stream stopped.");
  });
  unmount();

  server.use(http.get("*/api/containers/web/logs", () => new HttpResponse(null, { status: 401 })));
  const unauth = renderHook(() => useLogStream("web"));
  await act(() => vi.advanceTimersByTimeAsync(100));
  expect(unauth.result.current.error).toBeNull();
});

test("unmount closes the stream and cancels a waiting frame", async () => {
  const { unmount } = renderHook(() => useLogStream("web"));
  await waitFor(() => {
    expect(FakeSse.instances).toHaveLength(1);
  });
  const source = FakeSse.last;
  send("a");
  await waitFor(() => {
    expect(frames).toHaveLength(1);
  });

  unmount();

  expect(source.closed).toBe(true);
  expect(cancelAnimationFrame).toHaveBeenCalledTimes(1);
});

test("unmount with no waiting frame cancels nothing", async () => {
  const { unmount } = renderHook(() => useLogStream("web"));
  await waitFor(() => {
    expect(FakeSse.instances).toHaveLength(1);
  });

  unmount();

  expect(cancelAnimationFrame).not.toHaveBeenCalled();
});
