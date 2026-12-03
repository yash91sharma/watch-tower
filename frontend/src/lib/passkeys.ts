// Browser WebAuthn passkey helpers: feature check, native create/get ceremonies
// and WebAuthn Signal API synchronization.
import "webauthn-polyfills";

import { useEffect, useState } from "react";

import type {
  AuthenticationCredentialIn,
  PasskeyLoginOptions,
  PasskeyRegisterOptions,
  RegistrationCredentialIn,
} from "@/api/types";

interface SignalPublicKeyCredential {
  signalAllAcceptedCredentials?: (options: {
    rpId: string;
    userId: string;
    allAcceptedCredentialIds: string[];
  }) => Promise<void>;
  signalUnknownCredential?: (options: {
    rpId: string;
    credentialId: string;
  }) => Promise<void>;
}

/** Thrown when the admin closes or cancels the browser passkey prompt. */
export class PasskeyCancelledError extends Error {
  constructor(cause?: unknown) {
    super("Passkey prompt was cancelled.", { cause });
    this.name = "PasskeyCancelledError";
  }
}

const BASE64URL_RE = /^[A-Za-z0-9_-]+$/;
const AUTO_PASSKEY_KEY = "wt.autoPasskey";

/** True when this device starts the passkey prompt automatically on the Login page. */
export function isAutoPasskeyEnabled(): boolean {
  try {
    return localStorage.getItem(AUTO_PASSKEY_KEY) === "1";
  } catch {
    return false;
  }
}

/** Save or clear the automatic passkey prompt preference for this device. */
export function setAutoPasskeyEnabled(enabled: boolean): void {
  try {
    if (enabled) {
      localStorage.setItem(AUTO_PASSKEY_KEY, "1");
    } else {
      localStorage.removeItem(AUTO_PASSKEY_KEY);
    }
  } catch {
    // Ignore storage errors in restricted browser modes.
  }
}

/** True when `value` is a non-empty unpadded Base64URL text (required by Signal API). */
export function isValidBase64Url(value: string): boolean {
  return value.length > 0 && value.length % 4 !== 1 && BASE64URL_RE.test(value);
}

/** True when this browser context supports WebAuthn passkeys. */
export async function isPasskeySupported(): Promise<boolean> {
  if (
    typeof window === "undefined" ||
    !("PublicKeyCredential" in window) ||
    !("credentials" in navigator) ||
    typeof navigator.credentials.create !== "function" ||
    typeof navigator.credentials.get !== "function" ||
    typeof PublicKeyCredential.parseCreationOptionsFromJSON !== "function" ||
    typeof PublicKeyCredential.parseRequestOptionsFromJSON !== "function"
  ) {
    return false;
  }
  if (typeof PublicKeyCredential.getClientCapabilities === "function") {
    try {
      await PublicKeyCredential.getClientCapabilities();
    } catch {
      return false;
    }
  }
  return true;
}

/** React hook for browser passkey support (kept outside QueryClient so session clears never drop it). */
export function usePasskeySupported(): boolean | undefined {
  const [supported, setSupported] = useState<boolean | undefined>(undefined);
  useEffect(() => {
    let active = true;
    void isPasskeySupported().then((result) => {
      if (active) setSupported(result);
    });
    return () => {
      active = false;
    };
  }, []);
  return supported;
}

function errorName(error: unknown): string {
  if (typeof error === "object" && error !== null && "name" in error && typeof error.name === "string") {
    return error.name;
  }
  return "";
}

/** Open the browser prompt to create a new passkey and serialize it as JSON. */
export async function createBrowserPasskey(
  options: PasskeyRegisterOptions,
): Promise<RegistrationCredentialIn> {
  const publicKey = PublicKeyCredential.parseCreationOptionsFromJSON(options);
  let credential: Credential | null;
  try {
    credential = await navigator.credentials.create({ publicKey });
  } catch (error) {
    const name = errorName(error);
    if (name === "NotAllowedError" || name === "AbortError") {
      throw new PasskeyCancelledError(error);
    }
    if (name === "InvalidStateError") {
      throw new Error("This device already has a passkey for WT.", { cause: error });
    }
    if (name === "SecurityError") {
      throw new Error("Passkeys need HTTPS (or localhost) and a valid domain name.", { cause: error });
    }
    throw new Error("Could not create the passkey.", { cause: error });
  }
  if (!credential) {
    throw new Error("Could not create the passkey.");
  }
  return (credential as PublicKeyCredential).toJSON() as RegistrationCredentialIn;
}

/** Open the browser prompt to sign in with an existing passkey and serialize it as JSON. */
export async function getBrowserPasskey(
  options: PasskeyLoginOptions,
  signal?: AbortSignal,
): Promise<AuthenticationCredentialIn> {
  const publicKey = PublicKeyCredential.parseRequestOptionsFromJSON(options);
  let credential: Credential | null;
  try {
    credential = await navigator.credentials.get(signal ? { publicKey, signal } : { publicKey });
  } catch (error) {
    const name = errorName(error);
    if (name === "NotAllowedError" || name === "AbortError") {
      throw new PasskeyCancelledError(error);
    }
    if (name === "SecurityError") {
      throw new Error("Passkeys need HTTPS (or localhost) and a valid domain name.", { cause: error });
    }
    throw new Error("Could not read the passkey.", { cause: error });
  }
  if (!credential) {
    throw new Error("Could not read the passkey.");
  }
  return (credential as PublicKeyCredential).toJSON() as AuthenticationCredentialIn;
}

function signalApi(): SignalPublicKeyCredential | null {
  if (typeof window === "undefined" || !("PublicKeyCredential" in window)) {
    return null;
  }
  return PublicKeyCredential as unknown as SignalPublicKeyCredential;
}

/** Sync the server's accepted credential IDs with the browser password manager. */
export async function syncAcceptedPasskeys(
  rpId: string | null,
  userId: string,
  credentialIds: string[],
): Promise<void> {
  const api = signalApi();
  if (!api?.signalAllAcceptedCredentials || !rpId) return;
  if (!isValidBase64Url(userId) || !credentialIds.every(isValidBase64Url)) {
    console.warn("SignalAllAcceptedCredentials skipped: invalid Base64URL ID.");
    return;
  }
  try {
    await api.signalAllAcceptedCredentials({
      rpId,
      userId,
      allAcceptedCredentialIds: credentialIds,
    });
  } catch (error) {
    console.warn("SignalAllAcceptedCredentials warning:", error);
  }
}

/** Tell the browser password manager that a credential ID is not on the server. */
export async function signalUnknownPasskey(
  rpId: string,
  credentialId: string,
): Promise<void> {
  const api = signalApi();
  if (!api?.signalUnknownCredential) return;
  if (!rpId || !isValidBase64Url(credentialId)) {
    console.warn("SignalUnknownCredential skipped: invalid rpId or credentialId.");
    return;
  }
  try {
    await api.signalUnknownCredential({ rpId, credentialId });
  } catch (error) {
    console.warn("SignalUnknownCredential warning:", error);
  }
}
