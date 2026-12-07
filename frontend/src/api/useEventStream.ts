// Live updates from GET /api/stream. The events only name what changed, so the hook
// refetches the matching queries. It also gives the WT and Docker connection state.
import { type QueryKey, useQueryClient } from "@tanstack/react-query";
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

export function useEventStream(): { wt: boolean; docker: boolean } {
  const queryClient = useQueryClient();
  const [wt, setWt] = useState(true);
  const [docker, setDocker] = useState(true);

  useEffect(() => {
    let conn: SseConnection | null = null;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let lost = false;
    let stopped = false;
    const refetch = (queryKey: QueryKey) => void queryClient.invalidateQueries({ queryKey });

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
          if (event === "container") {
            refetch(containersQuery.queryKey);
          } else if (event === "check") {
            refetch(checkStatusQuery.queryKey);
            refetch(containersQuery.queryKey);
          } else if (event === "metrics") {
            const { kind } = JSON.parse(data) as MetricsEvent;
            if (kind === "current") {
              refetch(overviewKey);
            } else {
              refetch(sparklinesQuery.queryKey);
              refetch(historyKey);
            }
          } else if (event === "notification") {
            refetch(notificationsQuery.queryKey);
            refetch(overviewKey);
          } else if (event === "docker") {
            const { connected } = JSON.parse(data) as DockerEvent;
            setDocker(connected);
            if (connected) refetch(containersQuery.queryKey);
          }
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
      document.removeEventListener("visibilitychange", onVisibilityChange);
      disconnect();
    };
  }, [queryClient]);

  return { wt, docker };
}
