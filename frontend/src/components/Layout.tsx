// Page frame for the logged-in app: top nav, the sidebar, the page and a footer with the version.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { LogOut, PanelLeft } from "lucide-react";
import { useCallback, useId, type ReactNode } from "react";
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router";

import { authStateQuery, clearSessionCache } from "@/api/queries";
import { version } from "../../package.json";

import { api, unwrap } from "@/api/client";
import { useEventStream } from "@/api/useEventStream";
import { Logo } from "@/components/Logo";
import { NotificationBell } from "@/components/NotificationBell";
import { Sidebar, useSidebar } from "@/components/Sidebar";
import { Button } from "@/components/ui/button";
import { clearTabToken, markManualLogout, safeReturnPath, useSessionLock } from "@/lib/sessionLock";

const DEFAULT_IDLE_SECONDS = 300;

export function Layout() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const location = useLocation();
  const sidebar = useSidebar();
  const sidebarId = useId();
  const authState = useQuery(authStateQuery);
  const idleTimeoutSeconds = authState.data?.idle_timeout_seconds ?? DEFAULT_IDLE_SECONDS;

  const lockSession = useCallback(() => {
    const from = safeReturnPath(location.pathname + location.search);
    clearTabToken();
    clearSessionCache(queryClient);
    void navigate("/login", { replace: true, state: { from } });
  }, [location.pathname, location.search, navigate, queryClient]);

  const { covered } = useSessionLock({ idleTimeoutSeconds, onLock: lockSession });

  const logout = useMutation({
    mutationFn: async () => {
      unwrap(await api.POST("/api/auth/logout"));
    },
    onSuccess: () => {
      markManualLogout();
      clearTabToken();
      clearSessionCache(queryClient);
      void navigate("/login", { replace: true, state: { skipAutoPasskey: true } });
    },
  });

  return (
    <div className="flex min-h-svh flex-col">
      {covered && <PrivacyCover />}
      <header className="border-b bg-header">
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
            <nav aria-label="Main" className="flex items-center gap-1">
              <NavItem to="/">Overview</NavItem>
              <NavItem to="/apps">Apps</NavItem>
              <NavItem to="/settings">Settings</NavItem>
            </nav>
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
        {sidebar.open && <Sidebar id={sidebarId} onNavigate={sidebar.closeOnSmallScreen} />}
        <div className="mx-auto flex w-full max-w-5xl min-w-0 flex-1 flex-col">
          <ConnectionBanner />
          <main className="flex-1 px-4 py-6">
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

// Live updates, and a banner while WT or Docker is not connected.
function ConnectionBanner() {
  const { wt, docker } = useEventStream();
  if (wt && docker) return null;
  return (
    <p role="status" className="bg-destructive-muted px-4 py-2 text-sm text-destructive">
      {wt ? "Docker is not connected. The data can be old." : "Watch Tower is not connected. Trying again…"}
    </p>
  );
}

// A nav link. It has a quiet raised look when its page is open.
function NavItem({ to, children }: { to: string; children: ReactNode }) {
  return (
    <Button asChild variant="ghost" size="sm">
      <NavLink to={to} end className="aria-[current=page]:bg-card aria-[current=page]:shadow-xs dark:aria-[current=page]:bg-accent">
        {children}
      </NavLink>
    </Button>
  );
}
