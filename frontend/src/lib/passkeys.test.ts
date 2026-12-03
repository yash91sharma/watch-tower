import { afterEach, expect, test, vi } from "vitest";

import {
  createBrowserPasskey,
  getBrowserPasskey,
  isPasskeySupported,
  isValidBase64Url,
  PasskeyCancelledError,
  signalUnknownPasskey,
  syncAcceptedPasskeys,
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
