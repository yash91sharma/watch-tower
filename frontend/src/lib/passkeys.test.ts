import { renderHook } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import {
  createBrowserPasskey,
  getBrowserPasskey,
  isPasskeySupported,
  PasskeyCancelledError,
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

test("usePasskeySupported does not set state after the component unmounts", async () => {
  stubBrowserPasskeys();
  const { result, unmount } = renderHook(() => usePasskeySupported());
  expect(result.current).toBeUndefined();
  unmount();
  // Let the support check finish after the unmount: no state update and no error.
  await new Promise((resolve) => setTimeout(resolve, 0));
  expect(result.current).toBeUndefined();
});
