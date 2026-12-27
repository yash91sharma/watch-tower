// The login token of this tab. It is only in RAM, never in sessionStorage or localStorage.
let tabToken: string | null = null;

/** The Bearer token of this tab. null if the tab is not logged in. */
export function getTabToken(): string | null {
  return tabToken;
}

export function setTabToken(token: string): void {
  tabToken = token;
}

export function clearTabToken(): void {
  tabToken = null;
}

/** The Authorization header of this tab, for requests that do not use the `api` client. */
export function authHeaders(): Record<string, string> {
  return tabToken ? { Authorization: `Bearer ${tabToken}` } : {};
}
