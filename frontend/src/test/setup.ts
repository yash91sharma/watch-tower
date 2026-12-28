// Vitest setup: DOM matchers, MSW server, streaming SSE helper, fake uPlot and ResizeObserver,
// a small screen (matchMedia), an empty window.scrollTo, and cleanup (DOM, handlers, storage, RAM token)
// after each test.
import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach, vi } from "vitest";

import { clearTabToken } from "@/api/tabToken";
import { setDesktop } from "@/test/media";
import { server } from "@/test/server";
import { FakeSse } from "@/test/sse";
import { FakeResizeObserver, plots, resizeCallbacks } from "@/test/uplot";

vi.mock("uplot", () => import("@/test/uplot"));

// jsdom has no scrollTo. The app shell calls it when a page opens.
window.scrollTo = () => undefined;

// A request with no handler fails the test.
beforeAll(() => {
  server.listen({ onUnhandledFrame: "error" });
});
beforeEach(() => {
  FakeSse.reset();
  clearTabToken();
  vi.stubGlobal("ResizeObserver", FakeResizeObserver);
  plots.length = 0;
  resizeCallbacks.length = 0;
  setDesktop(false);
});
afterEach(() => {
  cleanup();
  FakeSse.reset();
  clearTabToken();
  server.resetHandlers();
  localStorage.clear();
  sessionStorage.clear();
});
afterAll(() => {
  server.close();
});
