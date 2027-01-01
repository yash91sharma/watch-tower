// The session of this tab: login, lock and logout. The token itself is in api/tabToken.ts. The watch
// that locks the tab when the admin is away is in sessionLock.ts.
import type { QueryClient } from "@tanstack/react-query";

import { authStateQuery, clearSessionCache } from "@/api/queries";
import { clearTabToken, setTabToken } from "@/api/tabToken";
import type { AuthSession } from "@/api/types";

let manualLogout = false;

/** Save a login or setup result: the tab token in RAM, the auth state in the cache. */
export function saveLogin(queryClient: QueryClient, { tab_token, ...state }: AuthSession): void {
  setTabToken(tab_token);
  manualLogout = false;
  queryClient.setQueryData(authStateQuery.queryKey, state);
}

/** The router state of the Login page. */
interface LoginState {
  from?: string;
  skipAutoPasskey?: boolean;
}

/** The state of the current page as a login state. The page can have none, or another state. */
export function readLoginState(state: unknown): LoginState {
  return typeof state === "object" ? (state as LoginState | null) ?? {} : {};
}

/** Lock the tab: clear the RAM token and all cached session data, then open Login. */
export function lockToLogin(
  queryClient: QueryClient,
  navigate: (to: "/login", options: { replace: true; state: LoginState }) => unknown,
  state: LoginState,
): void {
  clearTabToken();
  clearSessionCache(queryClient);
  void navigate("/login", { replace: true, state });
}

/** Mark that the admin clicked Log out, so AuthGuard resets the post-login path to "/". */
export function markManualLogout(): void {
  manualLogout = true;
}

/** True after Log out, until the next login. */
export function isManualLogout(): boolean {
  return manualLogout;
}

/** Return a safe internal app path to reopen after login, or "/". */
export function safeReturnPath(raw: unknown): string {
  if (typeof raw !== "string") return "/";
  if (!raw.startsWith("/") || raw.startsWith("//") || /[\s\\]/.test(raw)) return "/";
  if (raw === "/login" || raw.startsWith("/login?") || raw === "/setup" || raw.startsWith("/setup?")) {
    return "/";
  }
  return raw;
}
