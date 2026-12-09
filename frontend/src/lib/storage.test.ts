import { act, renderHook } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { readStored, useStoredState, writeStored } from "@/lib/storage";

afterEach(() => {
  vi.restoreAllMocks();
});

test("write, read and remove a value", () => {
  writeStored("wt.test", "a");
  expect(readStored("wt.test")).toBe("a");
  expect(localStorage.getItem("wt.test")).toBe("a");

  writeStored("wt.test", null);
  expect(readStored("wt.test")).toBeNull();
});

test("a blocked storage gives no value, and a write does nothing", () => {
  const blocked = () => {
    throw new DOMException("blocked", "SecurityError");
  };
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(blocked);
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(blocked);
  vi.spyOn(Storage.prototype, "removeItem").mockImplementation(blocked);

  expect(readStored("wt.test")).toBeNull();
  expect(() => {
    writeStored("wt.test", "a");
    writeStored("wt.test", null);
  }).not.toThrow();
});

test("useStoredState reads the kept value and writes updates", () => {
  localStorage.setItem("wt.mode", "cpu");
  const { result } = renderHook(() => useStoredState("wt.mode", (raw) => (raw === "cpu" ? "cpu" : "name")));

  expect(result.current[0]).toBe("cpu");
  act(() => {
    result.current[1]("name");
  });
  expect(result.current[0]).toBe("name");
  expect(localStorage.getItem("wt.mode")).toBe("name");
});
