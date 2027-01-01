import { afterEach, expect, test, vi } from "vitest";

import { isValidBase64Url, signalUnknownPasskey, syncAcceptedPasskeys } from "@/lib/passkeySignal";
import { stubBrowserPasskeys } from "@/test/passkeys";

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
