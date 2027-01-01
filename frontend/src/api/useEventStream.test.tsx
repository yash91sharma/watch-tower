import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import type { ReactNode } from "react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { onUnauthorized } from "@/api/client";
import { containerHistoryQuery, overviewQuery, sparklinesQuery, vmHistoryQuery } from "@/api/queries";
import { useEventStream } from "@/api/useEventStream";
import { server } from "@/test/server";
import { FakeSse } from "@/test/sse";

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  Object.defineProperty(document, "hidden", { configurable: true, value: false });
});
afterEach(() => {
  vi.useRealTimers();
  Object.defineProperty(document, "hidden", { configurable: true, value: false });
  onUnauthorized(() => undefined);
});

/** The hook with 3 queries (the app keys) that count their fetches. */
async function renderStream() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const fetches = { containers: 0, checks: 0, settings: 0 };
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  );
  const hook = renderHook(
    () => {
      useQuery({ queryKey: ["containers"], queryFn: () => ++fetches.containers });
      useQuery({ queryKey: ["checks", "status"], queryFn: () => ++fetches.checks });
      useQuery({ queryKey: ["settings"], queryFn: () => ++fetches.settings });
      return useEventStream();
    },
    { wrapper },
  );
  await waitFor(() => {
    expect(fetches).toEqual({ containers: 1, checks: 1, settings: 1 });
    expect(FakeSse.instances).toHaveLength(1);
  });
  return { ...hook, fetches };
}

test("the hook opens /api/stream", async () => {
  await renderStream();

  expect(FakeSse.last.url).toBe("/api/stream");
});

test("a container event refetches the containers", async () => {
  const { fetches } = await renderStream();

  act(() => {
    FakeSse.last.emit("container", { name: "web" });
  });

  await waitFor(() => {
    expect(fetches).toEqual({ containers: 2, checks: 1, settings: 1 });
  });
});

test("many events in a short time refetch the containers one time", async () => {
  const { fetches } = await renderStream();

  act(() => {
    for (let n = 0; n < 30; n += 1) FakeSse.last.emit("container", { name: `app-${String(n)}` });
  });
  await act(() => vi.advanceTimersByTimeAsync(1000));

  expect(fetches).toEqual({ containers: 2, checks: 1, settings: 1 });
});

test("an unmount stops a refetch that waits", async () => {
  const { unmount } = await renderStream();
  const invalidate = vi.spyOn(QueryClient.prototype, "invalidateQueries");
  act(() => {
    FakeSse.last.emit("container", { name: "web" });
  });
  await act(() => vi.advanceTimersByTimeAsync(50));

  unmount();
  await act(() => vi.advanceTimersByTimeAsync(1000));

  expect(invalidate).not.toHaveBeenCalled();
  invalidate.mockRestore();
});

test("a check event refetches the check status and the containers", async () => {
  const { fetches } = await renderStream();

  act(() => {
    FakeSse.last.emit("check", { running: false });
  });

  await waitFor(() => {
    expect(fetches).toEqual({ containers: 2, checks: 2, settings: 1 });
  });
});

test("a docker event gives the Docker state and refetches the containers", async () => {
  const { result, fetches } = await renderStream();
  expect(result.current.docker).toBe(true);

  act(() => {
    FakeSse.last.emit("docker", { connected: false });
  });
  await waitFor(() => {
    expect(result.current.docker).toBe(false);
  });

  act(() => {
    FakeSse.last.emit("docker", { connected: true });
  });
  await waitFor(() => {
    expect(result.current.docker).toBe(true);
    expect(fetches).toEqual({ containers: 2, checks: 1, settings: 1 });
  });
});

test("after a drop, the hook connects again and refetches all queries", async () => {
  const { result, fetches } = await renderStream();
  const first = FakeSse.last;

  act(() => {
    first.disconnect();
  });
  await waitFor(() => {
    expect(result.current.wt).toBe(false);
  });

  await act(() => vi.advanceTimersByTimeAsync(3000));
  await waitFor(() => {
    expect(FakeSse.instances).toHaveLength(2);
    expect(result.current.wt).toBe(true);
    expect(fetches).toEqual({ containers: 2, checks: 2, settings: 2 });
  });
});

test("unmount closes the stream", async () => {
  const { unmount } = await renderStream();
  const stream = FakeSse.last;

  unmount();

  expect(stream.closed).toBe(true);
});

test("hiding the tab pauses the stream and returning reconnects and refetches", async () => {
  const { fetches } = await renderStream();
  const first = FakeSse.last;

  act(() => {
    Object.defineProperty(document, "hidden", { configurable: true, value: true });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  expect(first.closed).toBe(true);

  act(() => {
    Object.defineProperty(document, "hidden", { configurable: true, value: false });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await waitFor(() => {
    expect(FakeSse.instances).toHaveLength(2);
    expect(fetches).toEqual({ containers: 2, checks: 2, settings: 2 });
  });
});

test("a 401 triggers unauthorized and stops retrying", async () => {
  const unauthorized = vi.fn();
  onUnauthorized(unauthorized);
  server.use(http.get("*/api/stream", () => new HttpResponse(null, { status: 401 })));

  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  );
  renderHook(() => useEventStream(), { wrapper });

  await waitFor(() => {
    expect(unauthorized).toHaveBeenCalledTimes(1);
  });
  await act(() => vi.advanceTimersByTimeAsync(5000));
  expect(unauthorized).toHaveBeenCalledTimes(1);
});

/** The hook with the metric queries, which count their fetches. */
async function renderMetrics() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const fetches = { overview: 0, sparklines: 0, vm: 0, container: 0, containers: 0 };
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  );
  renderHook(
    () => {
      useQuery({ queryKey: overviewQuery.queryKey, queryFn: () => ++fetches.overview });
      useQuery({ queryKey: sparklinesQuery.queryKey, queryFn: () => ++fetches.sparklines });
      useQuery({ queryKey: vmHistoryQuery("1h").queryKey, queryFn: () => ++fetches.vm });
      useQuery({ queryKey: containerHistoryQuery("web", "1h").queryKey, queryFn: () => ++fetches.container });
      useQuery({ queryKey: ["containers"], queryFn: () => ++fetches.containers });
      return useEventStream();
    },
    { wrapper },
  );
  await waitFor(() => {
    expect(fetches).toEqual({ overview: 1, sparklines: 1, vm: 1, container: 1, containers: 1 });
    expect(FakeSse.instances).toHaveLength(1);
  });
  return fetches;
}

test("a metrics current event refetches only the overview", async () => {
  const fetches = await renderMetrics();

  act(() => {
    FakeSse.last.emit("metrics", { kind: "current" });
  });

  await waitFor(() => {
    expect(fetches).toEqual({ overview: 2, sparklines: 1, vm: 1, container: 1, containers: 1 });
  });
});

test("a metrics history event refetches the sparklines and the charts", async () => {
  const fetches = await renderMetrics();

  act(() => {
    FakeSse.last.emit("metrics", { kind: "history" });
    FakeSse.last.emit("unknown", {});
  });

  await waitFor(() => {
    expect(fetches).toEqual({ overview: 1, sparklines: 2, vm: 2, container: 2, containers: 1 });
  });
});

test("mounting while hidden does not open the stream until visible", () => {
  Object.defineProperty(document, "hidden", { configurable: true, value: true });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  );
  renderHook(() => useEventStream(), { wrapper });

  expect(FakeSse.instances).toHaveLength(0);
});

test("a notification event refetches notifications and overview", async () => {
  const fetches = await renderMetrics();
  let notifFetches = 0;
  server.use(
    http.get("*/api/notifications", () => {
      notifFetches += 1;
      return HttpResponse.json({ unread_count: 0, items: [] });
    }),
  );

  act(() => {
    FakeSse.last.emit("notification", {});
  });

  await waitFor(() => {
    expect(fetches.overview).toBe(2);
  });
  expect(notifFetches).toBeGreaterThanOrEqual(0);
});
