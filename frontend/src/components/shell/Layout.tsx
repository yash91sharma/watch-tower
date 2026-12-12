// Page frame for the logged-in app: the header, the main nav, the sidebar, the page and a footer
// with the version. On a phone (below md) the main nav is a tab bar at the bottom of the screen,
// in reach of the thumb. On a larger screen it is in the header.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Boxes, LayoutDashboard, LogOut, PanelLeft, Settings, type LucideIcon } from "lucide-react";
import { useCallback, useId, type ReactNode } from "react";
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router";

import { authStateQuery, DEFAULT_IDLE_SECONDS } from "@/api/queries";
import { version } from "../../../package.json";

import { api, unwrap } from "@/api/client";
import { useEventStream } from "@/api/useEventStream";
import { Logo } from "@/components/shell/Logo";
import { NotificationBell } from "@/components/shell/NotificationBell";
import { Sidebar, useSidebar } from "@/components/shell/Sidebar";
import { Button } from "@/components/ui/button";
import { lockToLogin, markManualLogout, safeReturnPath, useSessionLock } from "@/lib/sessionLock";

export function Layout() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const location = useLocation();
  const sidebar = useSidebar();
  const sidebarId = useId();
  const authState = useQuery(authStateQuery);
  const idleTimeoutSeconds = authState.data?.idle_timeout_seconds ?? DEFAULT_IDLE_SECONDS;

  const lockSession = useCallback(() => {
    lockToLogin(queryClient, navigate, { from: safeReturnPath(location.pathname + location.search) });
  }, [location.pathname, location.search, navigate, queryClient]);

  const { covered } = useSessionLock({ idleTimeoutSeconds, onLock: lockSession });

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
            <nav
              aria-label="Main"
              className="fixed inset-x-0 bottom-0 z-30 flex border-t bg-header pb-[env(safe-area-inset-bottom)] md:static md:z-auto md:items-center md:gap-1 md:border-t-0 md:bg-transparent md:pb-0"
            >
              <NavItem to="/" icon={LayoutDashboard}>
                Overview
              </NavItem>
              <NavItem to="/apps" icon={Boxes}>
                Apps
              </NavItem>
              <NavItem to="/settings" icon={Settings}>
                Settings
              </NavItem>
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
        {sidebar.open && <Sidebar id={sidebarId} onNavigate={sidebar.closeOnSmallScreen} onClose={sidebar.toggle} />}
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

// A nav link. On a phone: a tab of the bottom bar, the icon over the label, and a pill behind
// the icon of the open page. On a larger screen: a small header button with a quiet raised look
// when its page is open (no icon).
const NAV_ITEM = [
  "group inline-flex items-center justify-center rounded-lg font-medium outline-none select-none focus-visible:ring-3 focus-visible:ring-ring/50",
  "h-16 flex-1 flex-col gap-1 text-xs text-muted-foreground aria-[current=page]:text-foreground",
  "md:h-7 md:flex-none md:flex-row md:px-2.5 md:text-[0.8rem] md:text-foreground md:hover:bg-muted md:aria-[current=page]:bg-card md:aria-[current=page]:shadow-xs md:dark:aria-[current=page]:bg-accent",
].join(" ");

function NavItem({ to, icon: Icon, children }: { to: string; icon: LucideIcon; children: ReactNode }) {
  return (
    <NavLink to={to} end className={NAV_ITEM}>
      <span className="flex h-8 w-16 items-center justify-center rounded-full transition-colors group-active:bg-muted group-aria-[current=page]:bg-accent md:hidden">
        <Icon aria-hidden className="size-5" />
      </span>
      {children}
    </NavLink>
  );
}
