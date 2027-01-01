import { afterEach, expect, test, vi } from "vitest";

import { devicePasskeyId, isAutoPasskeyEnabled, rememberDevicePasskey, setAutoPasskeyEnabled } from "@/lib/passkeyDevice";

afterEach(() => {
  vi.restoreAllMocks();
});

test("auto-passkey device preference persists in localStorage and tolerates storage errors", () => {
  expect(isAutoPasskeyEnabled()).toBe(false);

  setAutoPasskeyEnabled(true);
  expect(localStorage.getItem("wt.autoPasskey")).toBe("1");
  expect(isAutoPasskeyEnabled()).toBe(true);

  setAutoPasskeyEnabled(false);
  expect(localStorage.getItem("wt.autoPasskey")).toBeNull();
  expect(isAutoPasskeyEnabled()).toBe(false);

  vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
    throw new Error("blocked");
  });
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new Error("blocked");
  });
  vi.spyOn(Storage.prototype, "removeItem").mockImplementation(() => {
    throw new Error("blocked");
  });
  expect(isAutoPasskeyEnabled()).toBe(false);
  expect(() => {
    setAutoPasskeyEnabled(true);
    setAutoPasskeyEnabled(false);
  }).not.toThrow();
});

test("the device passkey ID keeps only passkeys that are on this device", () => {
  expect(devicePasskeyId()).toBeNull();

  // A passkey on a phone or a security key (cross-platform) is not on this device.
  rememberDevicePasskey({ id: "cm9hbWluZy1rZXk", authenticatorAttachment: "cross-platform" });
  expect(devicePasskeyId()).toBeNull();
  rememberDevicePasskey({ id: "bm8tYXR0YWNobWVudA" });
  expect(devicePasskeyId()).toBeNull();

  rememberDevicePasskey({ id: "dGVzdC1jcmVkLTE", authenticatorAttachment: "platform" });
  expect(localStorage.getItem("wt.devicePasskey")).toBe("dGVzdC1jcmVkLTE");
  expect(devicePasskeyId()).toBe("dGVzdC1jcmVkLTE");

  // A cross-platform passkey does not replace the ID of the passkey on this device.
  rememberDevicePasskey({ id: "cm9hbWluZy1rZXk", authenticatorAttachment: "cross-platform" });
  expect(devicePasskeyId()).toBe("dGVzdC1jcmVkLTE");
});
