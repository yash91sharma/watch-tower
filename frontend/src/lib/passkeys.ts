// Browser WebAuthn passkey helpers: the feature check and the native create/get ceremonies.
import { useEffect, useState } from "react";

import { ApiError } from "@/api/client";
import type {
  AuthenticationCredentialIn,
  PasskeyLoginOptions,
  PasskeyRegisterOptions,
  RegistrationCredentialIn,
} from "@/api/types";
import { signalUnknownPasskey } from "@/lib/passkeySignal";

/** Thrown when the admin closes or cancels the browser passkey prompt. */
export class PasskeyCancelledError extends Error {
  constructor(cause?: unknown) {
    super("Passkey prompt was cancelled.", { cause });
    this.name = "PasskeyCancelledError";
  }
}

const SECURITY_ERROR = "Passkeys need HTTPS (or localhost) and a valid domain name.";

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
