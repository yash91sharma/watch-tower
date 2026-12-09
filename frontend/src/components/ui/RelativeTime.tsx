// A time as "5 minutes ago", with the full time on hover.
// All RelativeTime nodes share one 60-second timer while at least one node is mounted.
import { useSyncExternalStore } from "react";

import { formatAgo, formatTime } from "@/lib/time";

let now = Date.now();
let timer: ReturnType<typeof setInterval> | null = null;
const listeners = new Set<() => void>();

function subscribe(listener: () => void) {
  if (listeners.size === 0) {
    now = Date.now();
    timer = setInterval(() => {
      now = Date.now();
      for (const item of listeners) item();
    }, 60_000);
  }
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
    if (listeners.size === 0 && timer !== null) {
      clearInterval(timer);
      timer = null;
    }
  };
}

function getSnapshot() {
  return now;
}

export function RelativeTime({ iso }: { iso: string }) {
  const current = useSyncExternalStore(subscribe, getSnapshot);
  return (
    <time dateTime={iso} title={formatTime(iso)}>
      {formatAgo(iso, current)}
    </time>
  );
}
