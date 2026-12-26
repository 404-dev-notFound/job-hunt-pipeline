import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { lazy, Suspense, useState } from "react";
import { createHashRouter, Navigate, RouterProvider, type RouteObject } from "react-router";
import { AccessGate } from "@/components/app/AccessGate";
import { AppShell } from "@/components/app/AppShell";
import { Skeleton } from "@/components/ui/misc";
import { AnnouncerProvider } from "@/lib/announcer";
import { PreferencesProvider } from "@/lib/preferences";
import { ApiError } from "@/api/client";

const Today = lazy(() => import("@/features/today/TodayPage"));
const JobsPage = lazy(() => import("@/features/jobs/JobsPage"));
const JobDetailPage = lazy(() => import("@/features/job-detail/JobDetailPage"));
const CvPage = lazy(() => import("@/features/cv/CvPage"));
const InsightsPage = lazy(() => import("@/features/insights/InsightsPage"));
const ActivityPage = lazy(() => import("@/features/activity/ActivityPage"));
const RunPage = lazy(() => import("@/features/activity/RunPage"));
const SettingsPage = lazy(() => import("@/features/settings/SettingsPage"));
const WizardRoutes = lazy(() => import("@/features/wizard/WizardRoutes"));
const NotFound = lazy(() => import("@/features/NotFound"));

const fallback = (
  <div className="flex flex-col gap-3" role="status" aria-label="Loading">
    <Skeleton className="h-8 w-48" />
    <Skeleton className="h-40 w-full" />
  </div>
);
const page = (element: React.ReactNode) => <Suspense fallback={fallback}>{element}</Suspense>;

export const routes: RouteObject[] = [
  {
    path: "/",
    element: <AppShell />,
    children: [
      { index: true, element: page(<Today />) },
      { path: "jobs", element: page(<JobsPage />) },
      { path: "jobs/:jobId", element: page(<JobDetailPage />) },
      { path: "cv", element: page(<CvPage />) },
      { path: "insights", element: page(<InsightsPage />) },
      { path: "activity", element: page(<ActivityPage />) },
      { path: "activity/:runId", element: page(<RunPage />) },
      { path: "settings", element: page(<SettingsPage />) },
      // First-run wizard (WP8) mounts here: /setup, /setup/:step
      { path: "setup/*", element: page(<WizardRoutes />) },
      { path: "home", element: <Navigate to="/" replace /> },
      { path: "*", element: page(<NotFound />) },
    ],
  },
];

const MAX_RETRIES = 2;
export const makeQueryClient = () =>
  new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 10_000,
        refetchOnWindowFocus: false,
        retry: (count, error) => !(error instanceof ApiError && error.status < 500) && count < MAX_RETRIES,
      },
    },
  });

/** Created only after AccessGate has taken the login token out of the address: the hash router would read it as a page. */
function BrowserRouter() {
  const [router] = useState(() => createHashRouter(routes));
  return <RouterProvider router={router} />;
}

export function App({ router }: { router?: ReturnType<typeof createHashRouter> }) {
  const [client] = useState(makeQueryClient);
  return (
    <PreferencesProvider>
      <QueryClientProvider client={client}>
        <AnnouncerProvider>
          <AccessGate>
            {router ? <RouterProvider router={router} /> : <BrowserRouter />}
          </AccessGate>
        </AnnouncerProvider>
      </QueryClientProvider>
    </PreferencesProvider>
  );
}
