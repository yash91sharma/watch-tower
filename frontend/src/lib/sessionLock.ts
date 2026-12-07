// Per-tab session lock: RAM-only tab token, activity-driven keepalive, visibility privacy cover,
// wall-clock idle and background timeout checks, and best-effort pagehide logout.
import type { QueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { api } from "@/api/client";
import { authStateQuery, clearSessionCache } from "@/api/queries";
import type { AuthSession } from "@/api/types";

const KEEPALIVE_INTERVAL_MS = 60_000;
const IDLE_CHECK_INTERVAL_MS = 15_000;
const ACTIVITY_EVENTS = ["pointerdown", "keydown", "wheel", "touchstart", "scroll"] as const;

// Strictly in browser RAM: never written to sessionStorage or localStorage.
let tabToken: string | null = null;
let manualLogout = false;

/** Return the active tab's Bearer token from RAM, or null. */
export function getTabToken(): string | null {
  return tabToken;
}

/** Store the tab's Bearer token in RAM after login or setup finish. */
export function setTabToken(token: string | null): void {
  tabToken = token;
  manualLogout = false;
}

/** Remove the tab's Bearer token from RAM. */
export function clearTabToken(): void {
  tabToken = null;
}

/** Save a login or setup result: the tab token in RAM, the auth state in the cache. */
export function saveLogin(queryClient: QueryClient, { tab_token, ...state }: AuthSession): void {
  setTabToken(tab_token);
  queryClient.setQueryData(authStateQuery.queryKey, state);
}

/** The router state of the Login page. */
export interface LoginState {
  from?: string;
  skipAutoPasskey?: boolean;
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

/** True after Log out, until the next login (setTabToken clears it). */
export function isManualLogout(): boolean {
  return manualLogout;
}

/** Authorization header for the active tab token, or an empty object. */
export function authHeaders(): Record<string, string> {
  return tabToken ? { Authorization: `Bearer ${tabToken}` } : {};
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

/** Send a best-effort logout for `token` (used on idle lock and pagehide). */
function postLogout(token: string | null, keepalive: boolean): void {
  if (!token) return;
  void globalThis
    .fetch("/api/auth/logout", {
      method: "POST",
      keepalive,
      credentials: "same-origin",
      headers: { Authorization: `Bearer ${token}` },
    })
    .catch(() => undefined);
}

interface SessionLockOptions {
  idleTimeoutSeconds: number;
  onLock: () => void;
}

/**
 * Watch user activity, tab visibility, bfcache restore and pagehide while logged in.
 * Returns `covered: true` while the tab is hidden or verifying resume so the app renders
 * an opaque privacy cover with no data flash.
 */
export function useSessionLock({ idleTimeoutSeconds, onLock }: SessionLockOptions): { covered: boolean } {
  const [covered, setCovered] = useState(() => document.hidden);
  const onLockRef = useRef(onLock);
  useEffect(() => {
    onLockRef.current = onLock;
  }, [onLock]);

  useEffect(() => {
    const idleMs = idleTimeoutSeconds * 1000;
    let lastActivityAt = Date.now();
    let lastKeepaliveAt = Date.now();
    let hiddenAt: number | null = document.hidden ? Date.now() : null;
    let locked = false;

    function lockNow(callLogout: boolean): void {
      if (locked) return;
      locked = true;
      const token = tabToken;
      clearTabToken();
      if (callLogout) postLogout(token, false);
      onLockRef.current();
    }

    async function sendKeepalive(): Promise<boolean> {
      lastKeepaliveAt = Date.now();
      try {
        const { response } = await api.POST("/api/auth/keepalive");
        if (response.status === 401) {
          locked = true;
          return false;
        }
        return true;
      } catch {
        // Network error while WT restarts: keep the view so ConnectionBanner shows it.
        return true;
      }
    }

    function verifyResume(): void {
      void sendKeepalive().then((ok) => {
        if (!locked && ok) {
          lastActivityAt = Date.now();
          setCovered(false);
        }
      });
    }

    function onActivity(): void {
      if (locked || document.hidden) return;
      const now = Date.now();
      lastActivityAt = now;
      if (now - lastKeepaliveAt >= KEEPALIVE_INTERVAL_MS) {
        void sendKeepalive();
      }
    }

    function onVisibilityChange(): void {
      if (document.hidden) {
        hiddenAt = Date.now();
        setCovered(true);
        return;
      }
      const now = Date.now();
      const hiddenElapsed = hiddenAt === null ? 0 : now - hiddenAt;
      hiddenAt = null;
      if (hiddenElapsed >= idleMs || now - lastActivityAt >= idleMs) {
        setCovered(true);
        lockNow(true);
        return;
      }
      verifyResume();
    }

    function onPageShow(event: PageTransitionEvent): void {
      if (!event.persisted) return;
      setCovered(true);
      if (!tabToken || Date.now() - lastActivityAt >= idleMs) {
        lockNow(false);
        return;
      }
      verifyResume();
    }

    function onPageHide(): void {
      const token = tabToken;
      clearTabToken();
      postLogout(token, true);
    }

    const timer = setInterval(() => {
      if (locked || document.hidden) return;
      const now = Date.now();
      if (now - lastActivityAt >= idleMs) {
        lockNow(true);
        return;
      }
      if (lastActivityAt > lastKeepaliveAt && now - lastKeepaliveAt >= KEEPALIVE_INTERVAL_MS) {
        void sendKeepalive();
      }
    }, IDLE_CHECK_INTERVAL_MS);

    for (const event of ACTIVITY_EVENTS) {
      window.addEventListener(event, onActivity, { passive: true });
    }
    document.addEventListener("visibilitychange", onVisibilityChange);
    window.addEventListener("pageshow", onPageShow);
    window.addEventListener("pagehide", onPageHide);

    return () => {
      clearInterval(timer);
      for (const event of ACTIVITY_EVENTS) {
        window.removeEventListener(event, onActivity);
      }
      document.removeEventListener("visibilitychange", onVisibilityChange);
      window.removeEventListener("pageshow", onPageShow);
      window.removeEventListener("pagehide", onPageHide);
    };
  }, [idleTimeoutSeconds]);

  return { covered };
}
