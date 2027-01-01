// What this device keeps about passkeys: if the prompt starts automatically, and its own passkey.
import { useState } from "react";

import { readStored, writeStored } from "@/lib/storage";

const AUTO_PASSKEY_KEY = "wt.autoPasskey";
const DEVICE_PASSKEY_KEY = "wt.devicePasskey";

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
