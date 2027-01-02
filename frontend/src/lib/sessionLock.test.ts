import { act, renderHook } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { clearTabToken, getTabToken, setTabToken } from "@/api/tabToken";
import { useSessionLock } from "@/lib/sessionLock";
import { server } from "@/test/server";

function setHidden(hidden: boolean) {
  Object.defineProperty(document, "hidden", { configurable: true, value: hidden });
  document.dispatchEvent(new Event("visibilitychange"));
}

beforeEach(() => {
  vi.useFakeTimers();
  clearTabToken();
  Object.defineProperty(document, "hidden", { configurable: true, value: false });
});

afterEach(() => {
  vi.useRealTimers();
  clearTabToken();
  Object.defineProperty(document, "hidden", { configurable: true, value: false });
});

test("active input sends throttled keepalive at most once every 60 seconds", async () => {
  let keepalives = 0;
  server.use(
    http.post("*/api/auth/keepalive", () => {
      keepalives += 1;
      return HttpResponse.json({ expires_at: "2026-01-01T00:05:00Z", idle_timeout_seconds: 300 });
    }),
  );
  const onLock = vi.fn();
  renderHook(() => useSessionLock({ idleTimeoutSeconds: 300, onLock }));

  // Input right away does not send keepalive before 60 s.
  window.dispatchEvent(new Event("pointerdown"));
  await act(() => vi.advanceTimersByTimeAsync(30_000));
  expect(keepalives).toBe(0);

  // At 60 s, activity triggers one keepalive.
  await act(() => vi.advanceTimersByTimeAsync(30_000));
  window.dispatchEvent(new Event("keydown"));
  await act(() => vi.advanceTimersByTimeAsync(100));
  expect(keepalives).toBe(1);

  // More input inside the next 60 s does not send another keepalive.
  window.dispatchEvent(new Event("scroll"));
  await act(() => vi.advanceTimersByTimeAsync(10_000));
  expect(keepalives).toBe(1);
  expect(onLock).not.toHaveBeenCalled();
});

test("5 minutes with no user input locks the session and logs out", async () => {
  let logouts = 0;
  server.use(
    http.post("*/api/auth/logout", () => {
      logouts += 1;
      return new HttpResponse(null, { status: 204 });
    }),
  );
  setTabToken("tok-idle");
  const onLock = vi.fn();
  renderHook(() => useSessionLock({ idleTimeoutSeconds: 300, onLock }));

  await act(() => vi.advanceTimersByTimeAsync(285_000));
  expect(onLock).not.toHaveBeenCalled();

  await act(() => vi.advanceTimersByTimeAsync(15_000));
  expect(onLock).toHaveBeenCalledTimes(1);
  expect(logouts).toBe(1);
});

test("hiding sets privacy cover; resuming before 5 minutes verifies keepalive and uncovers", async () => {
  let keepalives = 0;
  server.use(
    http.post("*/api/auth/keepalive", () => {
      keepalives += 1;
      return HttpResponse.json({ expires_at: "2026-01-01T00:08:00Z", idle_timeout_seconds: 300 });
    }),
  );
  const onLock = vi.fn();
  const { result } = renderHook(() => useSessionLock({ idleTimeoutSeconds: 300, onLock }));
  expect(result.current.covered).toBe(false);

  act(() => {
    setHidden(true);
  });
  expect(result.current.covered).toBe(true);

  await act(() => vi.advanceTimersByTimeAsync(120_000));
  await act(async () => {
    setHidden(false);
    await Promise.resolve();
  });

  expect(keepalives).toBe(1);
  expect(onLock).not.toHaveBeenCalled();
  expect(result.current.covered).toBe(false);
});

test("resuming after 5 minutes hidden locks immediately while keeping privacy cover", async () => {
  let logouts = 0;
  server.use(
    http.post("*/api/auth/logout", () => {
      logouts += 1;
      return new HttpResponse(null, { status: 204 });
    }),
  );
  setTabToken("tok-hidden");
  const onLock = vi.fn();
  const { result } = renderHook(() => useSessionLock({ idleTimeoutSeconds: 300, onLock }));

  act(() => {
    setHidden(true);
  });
  expect(result.current.covered).toBe(true);

  await act(() => vi.advanceTimersByTimeAsync(300_000));
  await act(async () => {
    setHidden(false);
    await Promise.resolve();
  });

  expect(onLock).toHaveBeenCalledTimes(1);
  expect(result.current.covered).toBe(true);
  expect(logouts).toBe(1);
});

test("window.blur does not lock or cover the app", () => {
  const onLock = vi.fn();
  const { result } = renderHook(() => useSessionLock({ idleTimeoutSeconds: 300, onLock }));

  act(() => {
    window.dispatchEvent(new Event("blur"));
  });

  expect(onLock).not.toHaveBeenCalled();
  expect(result.current.covered).toBe(false);
});

test("pagehide sends keepalive logout and clears RAM token, and bfcache pageshow locks", async () => {
  let authHeader: string | null = null;
  server.use(
    http.post("*/api/auth/logout", ({ request }) => {
      authHeader = request.headers.get("authorization");
      return new HttpResponse(null, { status: 204 });
    }),
  );
  setTabToken("tok-hide");
  const onLock = vi.fn();
  renderHook(() => useSessionLock({ idleTimeoutSeconds: 300, onLock }));

  await act(async () => {
    window.dispatchEvent(new Event("pagehide"));
    await Promise.resolve();
  });
  expect(authHeader).toBe("Bearer tok-hide");
  expect(getTabToken()).toBeNull();

  const persisted = new PageTransitionEvent("pageshow", { persisted: true });
  act(() => {
    window.dispatchEvent(persisted);
  });
  expect(onLock).toHaveBeenCalledTimes(1);
});

test("resume keepalive 401 keeps cover up and network error uncovers cleanly", async () => {
  server.use(http.post("*/api/auth/keepalive", () => new HttpResponse(null, { status: 401 })));
  const onLock = vi.fn();
  const { result, unmount } = renderHook(() => useSessionLock({ idleTimeoutSeconds: 300, onLock }));

  act(() => {
    setHidden(true);
  });
  await act(async () => {
    setHidden(false);
    await Promise.resolve();
  });
  expect(result.current.covered).toBe(true);
  unmount();

  server.use(http.post("*/api/auth/keepalive", () => HttpResponse.error()));
  const second = renderHook(() => useSessionLock({ idleTimeoutSeconds: 300, onLock }));
  act(() => {
    setHidden(true);
  });
  await act(async () => {
    setHidden(false);
    await Promise.resolve();
  });
  expect(second.result.current.covered).toBe(false);
});

test("the cover stays when the tab hides again before the keepalive answer", async () => {
  const answers: (() => void)[] = [];
  server.use(
    http.post("*/api/auth/keepalive", async () => {
      await new Promise<void>((resolve) => {
        answers.push(resolve);
      });
      return HttpResponse.json({ expires_at: "2026-01-01T00:05:00Z", idle_timeout_seconds: 300 });
    }),
  );
  const { result } = renderHook(() => useSessionLock({ idleTimeoutSeconds: 300, onLock: vi.fn() }));
  async function changeHidden(hidden: boolean) {
    await act(async () => {
      setHidden(hidden);
      await vi.advanceTimersByTimeAsync(100);
    });
  }
  async function answer(index: number) {
    await act(async () => {
      answers[index]?.();
      await vi.advanceTimersByTimeAsync(100);
    });
  }

  await changeHidden(true);
  await changeHidden(false);
  await changeHidden(true);
  await answer(0);
  expect(answers).toHaveLength(1);
  expect(result.current.covered).toBe(true);

  // The next return checks the session again and removes the cover.
  await changeHidden(false);
  await answer(1);
  expect(answers).toHaveLength(2);
  expect(result.current.covered).toBe(false);
});

test("periodic timer sends keepalive after earlier activity, and only a persisted pageshow locks", async () => {
  let keepalives = 0;
  server.use(
    http.post("*/api/auth/keepalive", () => {
      keepalives += 1;
      return HttpResponse.json({ expires_at: "2026-01-01T00:05:00Z", idle_timeout_seconds: 300 });
    }),
  );
  setTabToken("tok-valid");
  const onLock = vi.fn();
  const { result } = renderHook(() => useSessionLock({ idleTimeoutSeconds: 300, onLock }));

  // Input at 20 s, then wait until 60 s timer tick -> timer sends keepalive.
  await act(() => vi.advanceTimersByTimeAsync(20_000));
  window.dispatchEvent(new Event("pointerdown"));
  await act(() => vi.advanceTimersByTimeAsync(45_000));
  expect(keepalives).toBe(1);

  // A normal page load does nothing. A page from the bfcache always locks: pagehide ended its session.
  act(() => {
    window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: false }));
  });
  expect(onLock).not.toHaveBeenCalled();
  expect(result.current.covered).toBe(false);
  act(() => {
    window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true }));
  });
  expect(onLock).toHaveBeenCalledTimes(1);
  expect(result.current.covered).toBe(true);
  expect(keepalives).toBe(1);
});
