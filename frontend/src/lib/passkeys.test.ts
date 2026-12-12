import { renderHook } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import {
  createBrowserPasskey,
  devicePasskeyId,
  getBrowserPasskey,
  isAutoPasskeyEnabled,
  isPasskeySupported,
  isValidBase64Url,
  PasskeyCancelledError,
  rememberDevicePasskey,
  setAutoPasskeyEnabled,
  signalUnknownPasskey,
  syncAcceptedPasskeys,
  usePasskeySupported,
} from "@/lib/passkeys";
import {
  FAKE_AUTH_CREDENTIAL,
  FAKE_LOGIN_OPTIONS,
  FAKE_REG_CREDENTIAL,
  FAKE_REG_OPTIONS,
  stubBrowserPasskeys,
} from "@/test/passkeys";

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

test("isValidBase64Url enforces unpadded Base64URL rules", () => {
  expect(isValidBase64Url("dGVzdC1jcmVkLTE")).toBe(true);
  expect(isValidBase64Url("")).toBe(false);
  expect(isValidBase64Url("abcde")).toBe(false); // length % 4 === 1
  expect(isValidBase64Url("dGVzdA==")).toBe(false);
  expect(isValidBase64Url("cred:01")).toBe(false);
});

test("isPasskeySupported detects support, missing APIs and capability errors", async () => {
  stubBrowserPasskeys({ supported: false });
  expect(await isPasskeySupported()).toBe(false);

  stubBrowserPasskeys();
  expect(await isPasskeySupported()).toBe(true);

  stubBrowserPasskeys({ capabilitiesError: new Error("blocked") });
  expect(await isPasskeySupported()).toBe(false);

  // Also works when getClientCapabilities is absent on PublicKeyCredential.
  vi.stubGlobal("PublicKeyCredential", {
    parseCreationOptionsFromJSON: (input: unknown) => input,
    parseRequestOptionsFromJSON: (input: unknown) => input,
  });
  Object.defineProperty(navigator, "credentials", {
    configurable: true,
    value: { create: vi.fn(), get: vi.fn() },
  });
  expect(await isPasskeySupported()).toBe(true);

  // Loads webauthn-polyfills on demand when native JSON parsers are missing.
  vi.stubGlobal("PublicKeyCredential", function FakePublicKeyCredential() {
    return undefined;
  });
  expect(await isPasskeySupported()).toBe(true);
});

test("createBrowserPasskey and getBrowserPasskey serialize credentials and map errors", async () => {
  stubBrowserPasskeys();
  expect(await createBrowserPasskey(FAKE_REG_OPTIONS)).toEqual(FAKE_REG_CREDENTIAL);
  expect(await getBrowserPasskey(FAKE_LOGIN_OPTIONS)).toEqual(FAKE_AUTH_CREDENTIAL);

  stubBrowserPasskeys({ createError: new DOMException("Cancelled", "NotAllowedError") });
  await expect(createBrowserPasskey(FAKE_REG_OPTIONS)).rejects.toBeInstanceOf(PasskeyCancelledError);

  stubBrowserPasskeys({ getError: new DOMException("Aborted", "AbortError") });
  await expect(getBrowserPasskey(FAKE_LOGIN_OPTIONS)).rejects.toBeInstanceOf(PasskeyCancelledError);

  stubBrowserPasskeys({ createError: new DOMException("Duplicate", "InvalidStateError") });
  await expect(createBrowserPasskey(FAKE_REG_OPTIONS)).rejects.toThrow(
    "This device already has a passkey for WT.",
  );

  stubBrowserPasskeys({ createError: new DOMException("Bad RP", "SecurityError") });
  await expect(createBrowserPasskey(FAKE_REG_OPTIONS)).rejects.toThrow(
    "Passkeys need HTTPS (or localhost) and a valid domain name.",
  );

  stubBrowserPasskeys({ getError: new DOMException("Bad RP", "SecurityError") });
  await expect(getBrowserPasskey(FAKE_LOGIN_OPTIONS)).rejects.toThrow(
    "Passkeys need HTTPS (or localhost) and a valid domain name.",
  );

  stubBrowserPasskeys({ createResult: null });
  await expect(createBrowserPasskey(FAKE_REG_OPTIONS)).rejects.toThrow("Could not create the passkey.");

  stubBrowserPasskeys({ createError: new Error("boom") });
  await expect(createBrowserPasskey(FAKE_REG_OPTIONS)).rejects.toThrow("Could not create the passkey.");

  stubBrowserPasskeys({ getResult: null });
  await expect(getBrowserPasskey(FAKE_LOGIN_OPTIONS)).rejects.toThrow("Could not read the passkey.");

  stubBrowserPasskeys({ getError: new Error("boom") });
  await expect(getBrowserPasskey(FAKE_LOGIN_OPTIONS)).rejects.toThrow("Could not read the passkey.");

  const { get } = stubBrowserPasskeys();
  const controller = new AbortController();
  await getBrowserPasskey(FAKE_LOGIN_OPTIONS, controller.signal);
  expect(get).toHaveBeenCalledWith({
    publicKey: FAKE_LOGIN_OPTIONS,
    signal: controller.signal,
  });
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

test("usePasskeySupported does not set state after the component unmounts", async () => {
  stubBrowserPasskeys();
  const { result, unmount } = renderHook(() => usePasskeySupported());
  expect(result.current).toBeUndefined();
  unmount();
  // Let the support check finish after the unmount: no state update and no error.
  await new Promise((resolve) => setTimeout(resolve, 0));
  expect(result.current).toBeUndefined();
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

test("Signal API helpers sync when supported, validate Base64URL, and warn on errors", async () => {
  const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);

  // Unsupported browser or missing Signal API is a silent no-op.
  stubBrowserPasskeys({ supported: false });
  await syncAcceptedPasskeys("localhost", "MDEyMzQ1Njc4OWFiY2RlZg", ["dGVzdC1jcmVkLTE"]);
  await signalUnknownPasskey("localhost", "dGVzdC1jcmVkLTE");

  stubBrowserPasskeys({ withSignals: false });
  await syncAcceptedPasskeys("localhost", "MDEyMzQ1Njc4OWFiY2RlZg", ["dGVzdC1jcmVkLTE"]);
  await signalUnknownPasskey("localhost", "dGVzdC1jcmVkLTE");
  expect(warn).not.toHaveBeenCalled();

  // Null rpId is a silent no-op (for example IP address host).
  const { signalAllAcceptedCredentials, signalUnknownCredential } = stubBrowserPasskeys();
  await syncAcceptedPasskeys(null, "MDEyMzQ1Njc4OWFiY2RlZg", []);
  expect(signalAllAcceptedCredentials).not.toHaveBeenCalled();

  // Valid IDs call the Signal API with server rpId.
  await syncAcceptedPasskeys("wt.example.com", "MDEyMzQ1Njc4OWFiY2RlZg", ["dGVzdC1jcmVkLTE"]);
  expect(signalAllAcceptedCredentials).toHaveBeenCalledWith({
    rpId: "wt.example.com",
    userId: "MDEyMzQ1Njc4OWFiY2RlZg",
    allAcceptedCredentialIds: ["dGVzdC1jcmVkLTE"],
  });

  await signalUnknownPasskey("wt.example.com", "dGVzdC1jcmVkLTE");
  expect(signalUnknownCredential).toHaveBeenCalledWith({
    rpId: "wt.example.com",
    credentialId: "dGVzdC1jcmVkLTE",
  });

  // Malformed Base64URL skips and warns instead of throwing.
  await syncAcceptedPasskeys("wt.example.com", "bad:id", ["dGVzdC1jcmVkLTE"]);
  await signalUnknownPasskey("", "bad:id");
  expect(warn).toHaveBeenCalledTimes(2);

  // Throwing Signal API logs console.warn instead of console.error or throwing.
  stubBrowserPasskeys({
    signalAllError: new Error("sync failed"),
    signalUnknownError: new Error("unknown failed"),
  });
  await syncAcceptedPasskeys("wt.example.com", "MDEyMzQ1Njc4OWFiY2RlZg", []);
  await signalUnknownPasskey("wt.example.com", "dGVzdC1jcmVkLTE");
  expect(warn).toHaveBeenCalledTimes(4);
});
