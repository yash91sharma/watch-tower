// App root: data cache and routes.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createBrowserRouter, RouterProvider } from "react-router";

import { onUnauthorized, shouldRetry } from "@/api/client";
import { lockToLogin, safeReturnPath } from "@/lib/sessionLock";
import { routes } from "@/routes";

// A return to the tab opens the event stream again, which refetches all data (useEventStream). So the
// queries do not also refetch on focus.
export const queryClient = new QueryClient({
  defaultOptions: { queries: { retry: shouldRetry, refetchOnWindowFocus: false } },
});
const router = createBrowserRouter(routes);
// Clear the RAM token and all cached session data, so nothing sensitive stays in memory after a 401.
onUnauthorized(() => {
  const from = safeReturnPath(router.state.location.pathname + router.state.location.search);
  lockToLogin(queryClient, (to, options) => router.navigate(to, options), { from });
});

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  );
}
