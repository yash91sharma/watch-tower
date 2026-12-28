// Queries for the API data. useEventStream refetches them by key.
import { queryOptions, type QueryClient } from "@tanstack/react-query";

import { api, unwrap } from "@/api/client";
import type { ContainerDetail, HistoryView, OverviewSort, RangeKey } from "@/api/types";

// The idle lock time before the auth state arrives. The same as the backend default.
export const DEFAULT_IDLE_SECONDS = 300;

// The auth guard reads the auth state. A 401 resets it.
export const authStateQuery = queryOptions({
  queryKey: ["auth", "state"],
  queryFn: async () => unwrap(await api.GET("/api/auth/state")),
  // The setup and login pages have no event stream.
  refetchOnWindowFocus: true,
});

/** Clear all cached private session data while keeping mounted auth-state observers attached. */
export function clearSessionCache(queryClient: QueryClient): void {
  const prev = queryClient.getQueryData(authStateQuery.queryKey);
  queryClient.removeQueries({
    predicate: (query) => query.queryKey[0] !== "auth",
  });
  queryClient.getMutationCache().clear();
  queryClient.setQueryData(authStateQuery.queryKey, {
    setup_required: false,
    logged_in: false,
    has_passkeys: prev?.has_passkeys ?? false,
    idle_timeout_seconds: prev?.idle_timeout_seconds ?? DEFAULT_IDLE_SECONDS,
    expires_at: null,
  });
  void queryClient.invalidateQueries({ queryKey: authStateQuery.queryKey });
}

export const containersQuery = queryOptions({
  queryKey: ["containers"],
  queryFn: async () => unwrap(await api.GET("/api/containers")),
});

export const checkStatusQuery = queryOptions({
  queryKey: ["checks", "status"],
  queryFn: async () => unwrap(await api.GET("/api/checks/status")),
});

export function containerQuery(name: string) {
  return queryOptions({
    queryKey: ["containers", name],
    queryFn: async () => unwrap(await api.GET("/api/containers/{name}", { params: { path: { name } } })),
  });
}

/**
 * After a save: show the values that the API saved at once. Then get the container and the list
 * again, because other values (for example the status) can change too.
 */
export function showSavedContainer(queryClient: QueryClient, name: string, saved: Partial<ContainerDetail>): void {
  queryClient.setQueryData(containerQuery(name).queryKey, (prev) => prev && { ...prev, ...saved });
  void queryClient.invalidateQueries({ queryKey: containersQuery.queryKey });
}

export const settingsQuery = queryOptions({
  queryKey: ["settings"],
  queryFn: async () => unwrap(await api.GET("/api/settings")),
});

export const pushQuery = queryOptions({
  queryKey: ["push"],
  queryFn: async () => unwrap(await api.GET("/api/push")),
});

export const passkeysQuery = queryOptions({
  queryKey: ["passkeys"],
  queryFn: async () => unwrap(await api.GET("/api/passkeys")),
});

export const mcpTokensQuery = queryOptions({
  queryKey: ["mcp-tokens"],
  queryFn: async () => unwrap(await api.GET("/api/mcp-tokens")),
});

export const notificationsQuery = queryOptions({
  queryKey: ["notifications"],
  queryFn: async () => unwrap(await api.GET("/api/notifications")),
});

// Metrics. The `metrics` event with kind "current" refetches the overview, with kind
// "history" the sparklines and all history queries (prefix ["metrics", "history"]).
export const overviewKey = ["metrics", "overview"] as const;

export function sortedOverviewQuery(sort: OverviewSort = "name") {
  return queryOptions({
    queryKey: [...overviewKey, sort],
    queryFn: async () =>
      unwrap(await api.GET("/api/metrics/overview", sort === "name" ? undefined : { params: { query: { sort } } })),
  });
}

export const overviewQuery = sortedOverviewQuery("name");

export const sparklinesQuery = queryOptions({
  queryKey: ["metrics", "sparklines"],
  queryFn: async () => unwrap(await api.GET("/api/metrics/sparklines")),
});

export const historyKey = ["metrics", "history"] as const;

export function vmHistoryQuery(range: RangeKey, view: HistoryView = "total") {
  return queryOptions({
    queryKey: [...historyKey, "vm", range, view],
    queryFn: async () =>
      unwrap(
        await api.GET("/api/metrics/vm/history", {
          params: { query: view === "total" ? { range } : { range, view } },
        }),
      ),
  });
}

export function containerHistoryQuery(name: string, range: RangeKey) {
  return queryOptions({
    queryKey: [...historyKey, "containers", name, range],
    queryFn: async () =>
      unwrap(
        await api.GET("/api/metrics/containers/{name}/history", { params: { path: { name }, query: { range } } }),
      ),
  });
}

/** The Traffic charts of a container. No charts: the app had no requests in the range. */
export function containerTrafficQuery(name: string, range: RangeKey) {
  return queryOptions({
    queryKey: [...historyKey, "containers", name, "traffic", range],
    queryFn: async () =>
      unwrap(
        await api.GET("/api/metrics/containers/{name}/traffic", { params: { path: { name }, query: { range } } }),
      ),
  });
}

/** The error lines chart and the top error types of a container. */
export function containerErrorsQuery(name: string, range: RangeKey) {
  return queryOptions({
    queryKey: [...historyKey, "containers", name, "errors", range],
    queryFn: async () =>
      unwrap(
        await api.GET("/api/metrics/containers/{name}/errors", { params: { path: { name }, query: { range } } }),
      ),
  });
}
