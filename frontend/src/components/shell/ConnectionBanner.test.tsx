import { act, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { renderRoute } from "@/test/render";
import { FakeSse } from "@/test/sse";

const WT_LOST = "Watch Tower is not connected. Trying again…";
const DOCKER_LOST = "Docker is not connected. The data can be old.";

afterEach(() => {
  vi.useRealTimers();
});

test("the banner shows when WT is not connected, and hides after the reconnect", async () => {
  renderRoute("/");
  await screen.findByRole("heading", { level: 1, name: "Overview" });
  await waitFor(() => {
    expect(FakeSse.instances).toHaveLength(1);
  });
  expect(screen.queryByRole("status")).not.toBeInTheDocument();

  vi.useFakeTimers({ shouldAdvanceTime: true });
  act(() => {
    FakeSse.last.disconnect();
  });
  expect(await screen.findByRole("status")).toHaveTextContent(WT_LOST);

  // The hook connects again after 3 s.
  await act(() => vi.advanceTimersByTimeAsync(3000));
  await waitFor(() => {
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });
});

test("the banner shows when Docker is not connected", async () => {
  renderRoute("/");
  await screen.findByRole("heading", { level: 1, name: "Overview" });
  await waitFor(() => {
    expect(FakeSse.instances).toHaveLength(1);
  });

  act(() => {
    FakeSse.last.emit("docker", { connected: false });
  });
  expect(await screen.findByRole("status")).toHaveTextContent(DOCKER_LOST);
  // It stays in view when the page scrolls.
  expect(screen.getByRole("status")).toHaveClass("sticky");

  act(() => {
    FakeSse.last.emit("docker", { connected: true });
  });
  await waitFor(() => {
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });
});
