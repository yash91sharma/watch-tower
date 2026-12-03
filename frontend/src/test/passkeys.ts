// Shared browser WebAuthn API stubs for Vitest tests.
import { vi } from "vitest";

import type {
  AuthenticationCredentialIn,
  PasskeyLoginOptions,
  PasskeyRegisterOptions,
  RegistrationCredentialIn,
} from "@/api/types";

export const FAKE_REG_OPTIONS: PasskeyRegisterOptions = {
  rp: { id: "localhost", name: "Watch Tower" },
  user: { id: "MDEyMzQ1Njc4OWFiY2RlZg", name: "admin", displayName: "Watch Tower Admin" },
  challenge: "Y2hhbGxlbmdlLWJ5dGVzLTEyMzQ1Njc4OTA",
  pubKeyCredParams: [{ type: "public-key", alg: -7 }],
  timeout: 60000,
  excludeCredentials: [],
  authenticatorSelection: {
    residentKey: "required",
    requireResidentKey: true,
    userVerification: "required",
  },
  attestation: "none",
};

export const FAKE_LOGIN_OPTIONS: PasskeyLoginOptions = {
  challenge: "bG9naW4tY2hhbGxlbmdlLTEyMzQ1Njc4OTA",
  timeout: 60000,
  rpId: "localhost",
  allowCredentials: [],
  userVerification: "required",
};

export const FAKE_REG_CREDENTIAL: RegistrationCredentialIn = {
  id: "dGVzdC1jcmVkLTE",
  rawId: "dGVzdC1jcmVkLTE",
  type: "public-key",
  authenticatorAttachment: "platform",
  response: {
    clientDataJSON: "Y2xpZW50LWRhdGE",
    attestationObject: "YXR0ZXN0YXRpb24",
    transports: ["internal", "hybrid"],
  },
};

export const FAKE_AUTH_CREDENTIAL: AuthenticationCredentialIn = {
  id: "dGVzdC1jcmVkLTE",
  rawId: "dGVzdC1jcmVkLTE",
  type: "public-key",
  authenticatorAttachment: "platform",
  response: {
    clientDataJSON: "Y2xpZW50LWRhdGE",
    authenticatorData: "YXV0aC1kYXRh",
    signature: "c2lnbmF0dXJl",
    userHandle: "MDEyMzQ1Njc4OWFiY2RlZg",
  },
};

export function stubBrowserPasskeys(
  options: {
    supported?: boolean;
    withSignals?: boolean;
    createResult?: RegistrationCredentialIn | null;
    createError?: Error;
    getResult?: AuthenticationCredentialIn | null;
    getError?: Error;
    capabilitiesError?: Error;
    signalAllError?: Error;
    signalUnknownError?: Error;
  } = {},
) {
  const create = vi.fn();
  const get = vi.fn();
  const signalAllAcceptedCredentials = vi.fn().mockImplementation(() => {
    if (options.signalAllError) return Promise.reject(options.signalAllError);
    return Promise.resolve();
  });
  const signalUnknownCredential = vi.fn().mockImplementation(() => {
    if (options.signalUnknownError) return Promise.reject(options.signalUnknownError);
    return Promise.resolve();
  });

  if (options.supported === false) {
    // Delete PublicKeyCredential if present in jsdom.
    Reflect.deleteProperty(window, "PublicKeyCredential");
    return { create, get, signalAllAcceptedCredentials, signalUnknownCredential };
  }

  create.mockImplementation(() => {
    if (options.createError) return Promise.reject(options.createError);
    if (options.createResult === null) return Promise.resolve(null);
    const json = options.createResult ?? FAKE_REG_CREDENTIAL;
    return Promise.resolve({ id: json.id, toJSON: () => json });
  });

  get.mockImplementation(() => {
    if (options.getError) return Promise.reject(options.getError);
    if (options.getResult === null) return Promise.resolve(null);
    const json = options.getResult ?? FAKE_AUTH_CREDENTIAL;
    return Promise.resolve({ id: json.id, toJSON: () => json });
  });

  const pkc: Record<string, unknown> = {
    parseCreationOptionsFromJSON: vi.fn((input: unknown) => input),
    parseRequestOptionsFromJSON: vi.fn((input: unknown) => input),
    getClientCapabilities: vi.fn(() => {
      if (options.capabilitiesError) return Promise.reject(options.capabilitiesError);
      return Promise.resolve({ passkeyPlatformAuthenticator: true, conditionalGet: true });
    }),
  };
  if (options.withSignals !== false) {
    pkc.signalAllAcceptedCredentials = signalAllAcceptedCredentials;
    pkc.signalUnknownCredential = signalUnknownCredential;
  }

  vi.stubGlobal("PublicKeyCredential", pkc);
  Object.defineProperty(navigator, "credentials", {
    configurable: true,
    value: { create, get },
  });
  return { create, get, signalAllAcceptedCredentials, signalUnknownCredential };
}
