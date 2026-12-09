// All routes. The app shell (Layout) wraps the pages that need a login.
// Each page loads on demand so heavy modules (charts, virtual logs, settings) stay out of the core bundle.
import { lazy, Suspense, type ComponentType } from "react";
import type { RouteObject } from "react-router";

import { AuthGuard } from "@/components/shell/AuthGuard";
import { Layout } from "@/components/shell/Layout";
import { ErrorPage } from "@/pages/ErrorPage";

const fallback = <p className="px-4 py-8 text-center text-muted-foreground">Loading…</p>;

function lazyPage<M>(load: () => Promise<M>, pick: (module: M) => ComponentType) {
  const Page = lazy(async () => ({ default: pick(await load()) }));
  return (
    <Suspense fallback={fallback}>
      <Page />
    </Suspense>
  );
}

export const routes: RouteObject[] = [
  {
    path: "/setup",
    element: <AuthGuard area="setup">{lazyPage(() => import("@/pages/SetupPage"), (m) => m.SetupPage)}</AuthGuard>,
    errorElement: <ErrorPage />,
  },
  {
    path: "/login",
    element: <AuthGuard area="login">{lazyPage(() => import("@/pages/LoginPage"), (m) => m.LoginPage)}</AuthGuard>,
    errorElement: <ErrorPage />,
  },
  {
    element: (
      <AuthGuard area="app">
        <Layout />
      </AuthGuard>
    ),
    errorElement: <ErrorPage />,
    children: [
      { path: "/", element: lazyPage(() => import("@/pages/OverviewPage"), (m) => m.OverviewPage) },
      { path: "/apps", element: lazyPage(() => import("@/pages/AppsPage"), (m) => m.AppsPage) },
      { path: "/containers/:name", element: lazyPage(() => import("@/pages/ContainerPage"), (m) => m.ContainerPage) },
      { path: "/containers/:name/logs", element: lazyPage(() => import("@/pages/LogsPage"), (m) => m.LogsPage) },
      { path: "/settings", element: lazyPage(() => import("@/pages/SettingsPage"), (m) => m.SettingsPage) },
      { path: "*", element: lazyPage(() => import("@/pages/NotFoundPage"), (m) => m.NotFoundPage) },
    ],
  },
];
