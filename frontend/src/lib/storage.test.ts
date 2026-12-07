import { afterEach, expect, test, vi } from "vitest";

import { readStored, writeStored } from "@/lib/storage";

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
