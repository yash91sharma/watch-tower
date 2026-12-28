// Vitest setup: DOM matchers, MSW server, streaming SSE helper, fake uPlot and ResizeObserver,
// a small screen (matchMedia), an empty window.scrollTo, and cleanup (DOM, handlers, storage, RAM token)
// after each test.
import "@testing-library/jest-dom/vitest";
import { cleanup, configure } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach, vi } from "vitest";

import { clearTabToken } from "@/api/tabToken";
import { setDesktop } from "@/test/media";
import { server } from "@/test/server";
import { FakeSse } from "@/test/sse";
import { FakeResizeObserver, plots, resizeCallbacks } from "@/test/uplot";

// How long findBy and waitFor wait. The default of 1 s is too short for the first test of a file on a
// busy computer. It must be less than testTimeout in vite.config.ts, so that the error names the element.
configure({ asyncUtilTimeout: 5_000 });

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
