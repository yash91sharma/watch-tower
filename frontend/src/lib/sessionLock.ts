// The watch that locks the tab when the admin is away. session.ts has the login, lock and logout.
import { useEffect, useEffectEvent, useState } from "react";

import { api } from "@/api/client";
import { clearTabToken, getTabToken } from "@/api/tabToken";

const KEEPALIVE_INTERVAL_MS = 60_000;
const IDLE_CHECK_INTERVAL_MS = 15_000;
const ACTIVITY_EVENTS = ["pointerdown", "keydown", "wheel", "touchstart", "scroll"] as const;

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
  const lock = useEffectEvent(onLock);

  useEffect(() => {
    const idleMs = idleTimeoutSeconds * 1000;
    let lastActivityAt = Date.now();
    let lastKeepaliveAt = Date.now();
    let hiddenAt: number | null = document.hidden ? Date.now() : null;
    let locked = false;

    function lockNow(callLogout: boolean): void {
      if (locked) return;
      locked = true;
      const token = getTabToken();
      clearTabToken();
      if (callLogout) postLogout(token, false);
      lock();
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
        // Hidden again before the answer: keep the cover. The next return verifies again.
        if (!locked && ok && !document.hidden) {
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
      // pagehide logged out and cleared the token, so a page from the bfcache has no session.
      setCovered(true);
      lockNow(false);
    }

    function onPageHide(): void {
      const token = getTabToken();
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
