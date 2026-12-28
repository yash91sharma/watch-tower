import { act, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { renderRoute } from "@/test/render";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

test("a new page opens at its top, and Back returns to the old scroll position", async () => {
  const scroll = vi.spyOn(window, "scrollTo");
  const { router } = renderRoute("/");
  await screen.findByRole("heading", { level: 1, name: "Overview" });
  vi.stubGlobal("scrollY", 1800);

  await act(() => router.navigate("/containers/web"));
  await screen.findByRole("heading", { level: 1, name: "web" });
  expect(scroll).toHaveBeenLastCalledWith(0, 0);

  vi.stubGlobal("scrollY", 0);
  await act(() => router.navigate(-1));
  await screen.findByRole("heading", { level: 1, name: "Overview" });
  expect(scroll).toHaveBeenLastCalledWith(0, 1800);
});
