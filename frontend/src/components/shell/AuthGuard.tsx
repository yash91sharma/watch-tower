// Auth guard: shows its page only in the matching auth state. Else it opens the page for the state.
import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { Navigate, useLocation } from "react-router";

import { authStateQuery } from "@/api/queries";
import { PageLoading } from "@/components/ui/PageLoading";
import { isManualLogout, readLoginState, safeReturnPath } from "@/lib/sessionLock";

type Area = "setup" | "login" | "app";

const areaPath: Record<Area, string> = { setup: "/setup", login: "/login", app: "/" };

export function AuthGuard({ area, children }: { area: Area; children: ReactNode }) {
  const location = useLocation();
  const { data, error } = useQuery(authStateQuery);
  if (!data) {
    // The router error boundary shows the error page. A failed refetch keeps the old
    // state (for example while WT restarts): the connection banner shows it.
    if (error) throw error;
    return <PageLoading />;
  }

  const target: Area = data.setup_required ? "setup" : data.logged_in ? "app" : "login";
  if (target !== area) {
    if (target === "login" && area === "app") {
      // Read only: React can render the guard again before the navigation ends.
      const wasManual = isManualLogout();
      const from = wasManual ? "/" : safeReturnPath(location.pathname + location.search);
      return <Navigate to="/login" replace state={{ from, skipAutoPasskey: wasManual }} />;
    }
    if (target === "app") {
      return <Navigate to={safeReturnPath(readLoginState(location.state).from)} replace />;
    }
    return <Navigate to={areaPath[target]} replace />;
  }
  return children;
}
