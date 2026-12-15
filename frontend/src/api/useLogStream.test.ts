import { act, renderHook, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { useLogStream } from "@/api/useLogStream";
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

function send(text: string, stream = "stdout") {
  act(() => {
    FakeSse.last.emit("message", { time: "2026-11-02T06:00:00Z", stream, text });
  });
}

const texts = (lines: { text: string }[]) => lines.map((item) => item.text);

test("the hook opens the logs SSE with the tail size", async () => {
  renderHook(() => useLogStream("my app", 500));

  await waitFor(() => {
    expect(FakeSse.instances).toHaveLength(1);
  });
  expect(FakeSse.last.url).toBe("/api/containers/my%20app/logs?tail=500");
});

test("new lines are added once per animation frame", async () => {
  const { result } = renderHook(() => useLogStream("web", 500));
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

test("a reconnect keeps the old lines until the new tail comes, then replaces them", async () => {
  const { result } = renderHook(() => useLogStream("web", 500));
  await waitFor(() => {
    expect(FakeSse.instances).toHaveLength(1);
  });
  send("a");
  send("b");
  await waitFor(() => {
    expect(frames).toHaveLength(1);
  });
  runFrames();
  expect(texts(result.current.lines)).toEqual(["a", "b"]);

  // Server drops the connection; hook reconnects after 3 s and WT sends the tail again.
  act(() => {
    FakeSse.last.disconnect();
  });
  await act(() => vi.advanceTimersByTimeAsync(3000));
  await waitFor(() => {
    expect(FakeSse.instances).toHaveLength(2);
  });
  // No empty log between the two streams.
  expect(texts(result.current.lines)).toEqual(["a", "b"]);
  send("a");
  send("b");
  send("c");
  await waitFor(() => {
    expect(frames).toHaveLength(1);
  });
  runFrames();

  expect(texts(result.current.lines)).toEqual(["a", "b", "c"]);
});

test("lines in a waiting frame at a reconnect are not added, and the next batches append", async () => {
  const { result } = renderHook(() => useLogStream("web", 500));
  await waitFor(() => {
    expect(FakeSse.instances).toHaveLength(1);
  });
  send("a");
  await waitFor(() => {
    expect(frames).toHaveLength(1);
  });
  runFrames();
  send("lost");
  await waitFor(() => {
    expect(frames).toHaveLength(1);
  });

  // The new stream sends the tail again, which has the lost line.
  act(() => {
    FakeSse.last.disconnect();
  });
  await act(() => vi.advanceTimersByTimeAsync(3000));
  await waitFor(() => {
    expect(FakeSse.instances).toHaveLength(2);
  });
  runFrames();
  expect(texts(result.current.lines)).toEqual(["a"]);

  send("a");
  send("lost");
  await waitFor(() => {
    expect(frames).toHaveLength(1);
  });
  runFrames();
  send("new");
  await waitFor(() => {
    expect(frames).toHaveLength(1);
  });
  runFrames();
  expect(texts(result.current.lines)).toEqual(["a", "lost", "new"]);
});

test("an error event as the first event of another container gives no old lines", async () => {
  const { result, rerender } = renderHook(({ name }) => useLogStream(name, 500), { initialProps: { name: "web" } });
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
  const { result } = renderHook(() => useLogStream("web", 500));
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

test("a new tail size opens a new stream and closes the old one", async () => {
  const { rerender } = renderHook(({ tail }) => useLogStream("web", tail), { initialProps: { tail: 500 } });
  await waitFor(() => {
    expect(FakeSse.instances).toHaveLength(1);
  });
  const first = FakeSse.last;

  rerender({ tail: 1000 });

  expect(first.closed).toBe(true);
  await waitFor(() => {
    expect(FakeSse.instances).toHaveLength(2);
  });
  expect(FakeSse.last.url).toBe("/api/containers/web/logs?tail=1000");
});

test("switching containers clears old lines before the new stream opens", async () => {
  const { result, rerender } = renderHook(({ name }) => useLogStream(name, 500), { initialProps: { name: "web" } });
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
    expect(result.current.error).toBe("The log stream stopped. Reload the page to try again.");
  });
});

test("an HTTP 4xx error gives the stopped message and does not reconnect, while 401 stays silent", async () => {
  server.use(http.get("*/api/containers/web/logs", () => new HttpResponse(null, { status: 404 })));
  const { result, unmount } = renderHook(() => useLogStream("web", 500));

  await waitFor(() => {
    expect(result.current.error).toBe("The log stream stopped. Reload the page to try again.");
  });
  unmount();

  server.use(http.get("*/api/containers/web/logs", () => new HttpResponse(null, { status: 401 })));
  const unauth = renderHook(() => useLogStream("web", 500));
  await act(() => vi.advanceTimersByTimeAsync(100));
  expect(unauth.result.current.error).toBeNull();
});

test("unmount closes the stream and cancels a waiting frame", async () => {
  const { unmount } = renderHook(() => useLogStream("web", 500));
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
  const { unmount } = renderHook(() => useLogStream("web", 500));
  await waitFor(() => {
    expect(FakeSse.instances).toHaveLength(1);
  });

  unmount();

  expect(cancelAnimationFrame).not.toHaveBeenCalled();
});
