// The WebAuthn Signal API: tells the password manager which passkeys WT accepts.

const BASE64URL_RE = /^[A-Za-z0-9_-]+$/;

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

/** True when `value` is a non-empty unpadded Base64URL text (required by Signal API). */
export function isValidBase64Url(value: string): boolean {
  return value.length > 0 && value.length % 4 !== 1 && BASE64URL_RE.test(value);
}

function signalApi(): SignalPublicKeyCredential | null {
  return "PublicKeyCredential" in window ? (PublicKeyCredential as unknown as SignalPublicKeyCredential) : null;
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
