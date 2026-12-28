// Page frame for the logged-in app: the header with the main nav, the sidebar, the page and a footer
// with the version. It also locks the session after the idle time.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { LogOut, PanelLeft } from "lucide-react";
import { useId } from "react";
import { Link, Outlet, ScrollRestoration, useLocation, useNavigate } from "react-router";

import { api, unwrap } from "@/api/client";
import { authStateQuery, DEFAULT_IDLE_SECONDS } from "@/api/queries";
import { ConnectionBanner } from "@/components/shell/ConnectionBanner";
import { Logo } from "@/components/shell/Logo";
import { MainNav } from "@/components/shell/MainNav";
import { NotificationBell } from "@/components/shell/NotificationBell";
import { Sidebar, useSidebar } from "@/components/shell/Sidebar";
import { Button } from "@/components/ui/button";
import { lockToLogin, markManualLogout, safeReturnPath, useSessionLock } from "@/lib/sessionLock";
import { version } from "../../../package.json";

export function Layout() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const location = useLocation();
  const sidebar = useSidebar();
  const sidebarId = useId();
  const authState = useQuery(authStateQuery);
  const idleTimeoutSeconds = authState.data?.idle_timeout_seconds ?? DEFAULT_IDLE_SECONDS;

  const { covered } = useSessionLock({
    idleTimeoutSeconds,
    onLock: () => {
      lockToLogin(queryClient, navigate, { from: safeReturnPath(location.pathname + location.search) });
    },
  });

  const logout = useMutation({
    mutationFn: async () => {
      unwrap(await api.POST("/api/auth/logout"));
    },
    onSuccess: () => {
      markManualLogout();
      lockToLogin(queryClient, navigate, { skipAutoPasskey: true });
    },
  });

  return (
    <div className="flex min-h-svh flex-col max-md:pb-tabbar">
      {/* A new page opens at its top. Back returns to the old scroll position. */}
      <ScrollRestoration />
      {covered && <PrivacyCover />}
      <header className="border-b bg-header pt-[env(safe-area-inset-top)]">
        <div className="flex items-center justify-between gap-2 px-2 py-3 sm:px-4">
          <div className="flex items-center gap-1">
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label="Sidebar"
              aria-expanded={sidebar.open}
              aria-controls={sidebar.open ? sidebarId : undefined}
              onClick={sidebar.toggle}
            >
              <PanelLeft aria-hidden />
            </Button>
            <Link to="/" className="flex items-center gap-2 rounded-md px-1 font-semibold">
              <Logo className="size-7" />
              {/* On a phone only the logo shows, so that the nav fits. */}
              <span className="max-sm:sr-only">WT</span>
            </Link>
          </div>
          <div className="flex items-center gap-1 sm:gap-2">
            <MainNav />
            <NotificationBell />
            {/* Log out is an action, not a page: a line keeps it apart from the nav. */}
            <span aria-hidden className="h-5 w-px bg-border" />
            <Button
              variant="ghost"
              size="sm"
              aria-label="Log out"
              title="Log out"
              disabled={logout.isPending}
              onClick={() => {
                logout.mutate();
              }}
            >
              <LogOut aria-hidden />
              {/* On a phone only the icon shows, so that the nav fits. */}
              <span className="max-sm:hidden">Log out</span>
            </Button>
          </div>
        </div>
      </header>
      <div className="flex flex-1 flex-col md:flex-row">
        {sidebar.open && <Sidebar id={sidebarId} onNavigate={sidebar.closeOnSmallScreen} onClose={sidebar.toggle} />}
        <div className="mx-auto flex w-full max-w-5xl min-w-0 flex-1 flex-col">
          <ConnectionBanner />
          {/* A column on a phone, so that a page can fill the free height (the logs page). */}
          <main className="flex-1 px-4 py-6 max-md:flex max-md:flex-col">
            <Outlet />
          </main>
        </div>
      </div>
      {/* The version of this build. The backend has the same version (a release test checks this). */}
      <footer className="border-t px-4 py-2 text-center text-xs text-muted-foreground">WT v{version}</footer>
    </div>
  );
}

// Opaque cover shown while the tab is hidden or verifying resume so app switchers capture no private data.
/** Covers the page while the session locks, so that no data shows. */
function PrivacyCover() {
  return (
    <div
      data-testid="privacy-cover"
      aria-label="Session locked"
      className="fixed inset-0 z-50 flex items-center justify-center bg-background"
    >
      <Logo className="size-12" />
    </div>
  );
}
