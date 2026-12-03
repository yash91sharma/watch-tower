// App root: data cache and routes.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createBrowserRouter, RouterProvider } from "react-router";

import { onUnauthorized, shouldRetry } from "@/api/client";
import { clearSessionCache } from "@/api/queries";
import { clearTabToken, safeReturnPath } from "@/lib/sessionLock";
import { routes } from "@/routes";

export const queryClient = new QueryClient({ defaultOptions: { queries: { retry: shouldRetry } } });
const router = createBrowserRouter(routes);
// Clear the RAM token and all cached session data, so nothing sensitive stays in memory after a 401.
onUnauthorized(() => {
  const from = safeReturnPath(router.state.location.pathname + router.state.location.search);
  clearTabToken();
  clearSessionCache(queryClient);
  void router.navigate("/login", { replace: true, state: { from } });
});

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  );
}
