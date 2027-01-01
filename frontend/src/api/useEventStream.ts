// Live updates from GET /api/stream. The events only name what changed, so the hook
// refetches the matching queries. It also gives the WT and Docker connection state.
import { hashKey, type QueryKey, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import {
  checkStatusQuery,
  containersQuery,
  historyKey,
  notificationsQuery,
  overviewKey,
  sparklinesQuery,
} from "@/api/queries";
import { connectSse, type SseConnection } from "@/api/sse";
import type { DockerEvent, MetricsEvent } from "@/api/types";

const RETRY_MS = 3000;
// Docker sends many events when a Compose project starts. The events of this time give 1 refetch.
const REFETCH_DELAY_MS = 200;

/** The keys of the queries that an event makes old. */
function changedKeys(event: string, data: string): QueryKey[] {
  switch (event) {
    case "container":
      return [containersQuery.queryKey];
    case "check":
      return [checkStatusQuery.queryKey, containersQuery.queryKey];
    case "metrics":
      return (JSON.parse(data) as MetricsEvent).kind === "current"
        ? [overviewKey]
        : [sparklinesQuery.queryKey, historyKey];
    case "notification":
      return [notificationsQuery.queryKey, overviewKey];
    case "docker":
      return (JSON.parse(data) as DockerEvent).connected ? [containersQuery.queryKey] : [];
    default:
      return [];
  }
}

export function useEventStream(): { wt: boolean; docker: boolean } {
  const queryClient = useQueryClient();
  const [wt, setWt] = useState(true);
  const [docker, setDocker] = useState(true);

  useEffect(() => {
    let conn: SseConnection | null = null;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let lost = false;
    let stopped = false;
    // The queries to refetch, by the hash of their key.
    const changed = new Map<string, QueryKey>();
    let refetch: ReturnType<typeof setTimeout> | undefined;

    function refetchChanged() {
      refetch = undefined;
      for (const queryKey of changed.values()) void queryClient.invalidateQueries({ queryKey });
      changed.clear();
    }

    function disconnect() {
      clearTimeout(retry);
      retry = undefined;
      conn?.close();
      conn = null;
    }

    function connect() {
      if (document.hidden) return;
      disconnect();
      conn = connectSse("/api/stream", {
        onOpen: () => {
          setWt(true);
          // The UI can have missed events while it was disconnected or hidden: get all data again.
          if (lost) void queryClient.invalidateQueries();
          lost = false;
        },
        onEvent: (event, data) => {
          if (event === "docker") setDocker((JSON.parse(data) as DockerEvent).connected);
          for (const queryKey of changedKeys(event, data)) changed.set(hashKey(queryKey), queryKey);
          if (changed.size > 0) refetch ??= setTimeout(refetchChanged, REFETCH_DELAY_MS);
        },
        onError: (status) => {
          conn = null;
          // 401 already triggered the global lock handler; stop retrying at once.
          if (status === 401 || stopped) return;
          lost = true;
          setWt(false);
          retry = setTimeout(connect, RETRY_MS);
        },
      });
    }

    function onVisibilityChange() {
      if (document.hidden) {
        lost = true;
        disconnect();
      } else {
        connect();
      }
    }

    document.addEventListener("visibilitychange", onVisibilityChange);
    connect();
    return () => {
      stopped = true;
      clearTimeout(refetch);
      document.removeEventListener("visibilitychange", onVisibilityChange);
      disconnect();
    };
  }, [queryClient]);

  return { wt, docker };
}
