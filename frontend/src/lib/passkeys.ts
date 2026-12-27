// Browser WebAuthn passkey helpers: feature check, native create/get ceremonies
// and WebAuthn Signal API synchronization.
import { useEffect, useState } from "react";

import { ApiError } from "@/api/client";
import type {
  AuthenticationCredentialIn,
  PasskeyLoginOptions,
  PasskeyRegisterOptions,
  RegistrationCredentialIn,
} from "@/api/types";
import { readStored, writeStored } from "@/lib/storage";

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
const DEVICE_PASSKEY_KEY = "wt.devicePasskey";
const SECURITY_ERROR = "Passkeys need HTTPS (or localhost) and a valid domain name.";

/** True when this device starts the passkey prompt automatically on the Login page. */
export function isAutoPasskeyEnabled(): boolean {
  return readStored(AUTO_PASSKEY_KEY) === "1";
}

/** Save or clear the automatic passkey prompt preference for this device. */
export function setAutoPasskeyEnabled(enabled: boolean): void {
  writeStored(AUTO_PASSKEY_KEY, enabled ? "1" : null);
}

/** React state synced with the local auto-passkey device preference. */
export function useAutoPasskey(): [boolean, (enabled: boolean) => void] {
  const [enabled, setEnabled] = useState(isAutoPasskeyEnabled);
  function update(next: boolean) {
    setAutoPasskeyEnabled(next);
    setEnabled(next);
  }
  return [enabled, update];
}

/**
 * The credential ID of the passkey on this device, or null. The browser does not tell which
 * passkeys a device has, so this device keeps the ID of the last passkey that it made or used.
 */
export function devicePasskeyId(): string | null {
  return readStored(DEVICE_PASSKEY_KEY);
}

/**
 * Keep the ID of a passkey that was made or used on this device. A passkey on a phone or on a
 * security key ("cross-platform", or no attachment) is not on this device: it is ignored.
 */
export function rememberDevicePasskey(credential: { id: string; authenticatorAttachment?: string | null }): void {
  if (credential.authenticatorAttachment === "platform") writeStored(DEVICE_PASSKEY_KEY, credential.id);
}

/** True when `value` is a non-empty unpadded Base64URL text (required by Signal API). */
export function isValidBase64Url(value: string): boolean {
  return value.length > 0 && value.length % 4 !== 1 && BASE64URL_RE.test(value);
}

/** True when the browser has WebAuthn, with or without the JSON helpers. */
function hasWebAuthn(): boolean {
  return "PublicKeyCredential" in window;
}

function hasJsonHelpers(): boolean {
  return (
    typeof PublicKeyCredential.parseCreationOptionsFromJSON === "function" &&
    typeof PublicKeyCredential.parseRequestOptionsFromJSON === "function"
  );
}

/** Load webauthn-polyfills only when the browser has WebAuthn without native JSON helpers. */
async function ensurePasskeyPolyfills(): Promise<void> {
  if (hasWebAuthn() && !hasJsonHelpers()) await import("webauthn-polyfills");
}

/** True when this browser context supports WebAuthn passkeys. */
export async function isPasskeySupported(): Promise<boolean> {
  await ensurePasskeyPolyfills();
  if (
    !hasWebAuthn() ||
    !("credentials" in navigator) ||
    typeof navigator.credentials.create !== "function" ||
    typeof navigator.credentials.get !== "function" ||
    !hasJsonHelpers()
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
  return typeof error === "object" && error !== null && "name" in error && typeof error.name === "string"
    ? error.name
    : "";
}

async function runCeremony<T>(
  run: () => Promise<Credential | null>,
  fallbackMessage: string,
  extraErrors?: Record<string, string>,
): Promise<T> {
  let credential: Credential | null;
  try {
    credential = await run();
  } catch (error) {
    const name = errorName(error);
    if (name === "NotAllowedError" || name === "AbortError") throw new PasskeyCancelledError(error);
    if (name === "SecurityError") throw new Error(SECURITY_ERROR, { cause: error });
    const extra = extraErrors?.[name];
    throw new Error(extra ?? fallbackMessage, { cause: error });
  }
  if (!credential) throw new Error(fallbackMessage);
  return (credential as PublicKeyCredential).toJSON() as T;
}

/** Open the browser prompt to create a new passkey and serialize it as JSON. */
export async function createBrowserPasskey(
  options: PasskeyRegisterOptions,
): Promise<RegistrationCredentialIn> {
  await ensurePasskeyPolyfills();
  const publicKey = PublicKeyCredential.parseCreationOptionsFromJSON(options);
  return runCeremony(
    () => navigator.credentials.create({ publicKey }),
    "Could not create the passkey.",
    { InvalidStateError: "This device already has a passkey for WT." },
  );
}

/** Open the browser prompt to sign in with an existing passkey and serialize it as JSON. */
export async function getBrowserPasskey(
  options: PasskeyLoginOptions,
  signal?: AbortSignal,
): Promise<AuthenticationCredentialIn> {
  await ensurePasskeyPolyfills();
  const publicKey = PublicKeyCredential.parseRequestOptionsFromJSON(options);
  return runCeremony(
    () => navigator.credentials.get(signal ? { publicKey, signal } : { publicKey }),
    "Could not read the passkey.",
  );
}

/**
 * Sign in with a passkey: open the browser prompt, then send the answer to WT with `finish`.
 * If WT does not know the passkey (404), tell the password manager.
 */
export async function signInWithPasskey<T>(
  options: PasskeyLoginOptions,
  finish: (credential: AuthenticationCredentialIn) => Promise<T>,
  signal?: AbortSignal,
): Promise<T> {
  const credential = await getBrowserPasskey(options, signal);
  try {
    return await finish(credential);
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) await signalUnknownPasskey(options.rpId, credential.id);
    throw error;
  }
}

function signalApi(): SignalPublicKeyCredential | null {
  return hasWebAuthn() ? (PublicKeyCredential as unknown as SignalPublicKeyCredential) : null;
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
    await api.signalAllAcceptedCredentials({ rpId, userId, allAcceptedCredentialIds: credentialIds });
  } catch (error) {
    console.warn("SignalAllAcceptedCredentials warning:", error);
  }
}

/** Tell the browser password manager that a credential ID is not on the server. */
export async function signalUnknownPasskey(rpId: string, credentialId: string): Promise<void> {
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
