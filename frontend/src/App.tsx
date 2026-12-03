// App root: data cache and routes.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createBrowserRouter, RouterProvider } from "react-router";

import { onUnauthorized, shouldRetry } from "@/api/client";
import { clearSessionCache } from "@/api/queries";
import { routes } from "@/routes";

export const queryClient = new QueryClient({ defaultOptions: { queries: { retry: shouldRetry } } });
const router = createBrowserRouter(routes);
// Clear all cached session data, so that nothing sensitive stays in memory after a 401.
onUnauthorized(() => {
  clearSessionCache(queryClient);
  void router.navigate("/login");
});

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  );
}
