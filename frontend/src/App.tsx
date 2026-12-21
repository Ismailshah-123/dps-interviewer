import { Suspense, lazy } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { Navigate, Outlet, RouterProvider, createBrowserRouter } from 'react-router'
import { Toaster } from '@/components/ui/sonner'
import { TooltipProvider } from '@/components/ui/tooltip'
import { AppShell } from '@/components/AppShell'
import { AuthProvider } from '@/features/auth/AuthProvider'
// LoginPage stays EAGER: it is the first screen an unauthenticated visitor sees, and
// splitting it would put a second network round trip on the critical path.
import { LoginPage } from '@/features/auth/LoginPage'
import { ApiError } from '@/lib/api'

// Everything behind authentication is split per route. The build previously emitted one
// 802 kB bundle (242 kB gzipped), above Vite's own 500 kB warning -- every user paid for
// the admin screens on first load, including a teacher who will never open them. On a
// school's connection that is the difference between a usable first paint and a wait.
const DashboardPage = lazy(() => import('@/features/dashboard/DashboardPage').then(m => ({ default: m.DashboardPage })))
const CandidatesPage = lazy(() => import('@/features/candidates/CandidatesPage').then(m => ({ default: m.CandidatesPage })))
const CandidateDetailPage = lazy(() => import('@/features/candidates/CandidateDetailPage').then(m => ({ default: m.CandidateDetailPage })))
const InterviewListPage = lazy(() => import('@/features/interviews/InterviewListPage').then(m => ({ default: m.InterviewListPage })))
const InterviewWorkspace = lazy(() => import('@/features/interviews/InterviewWorkspace').then(m => ({ default: m.InterviewWorkspace })))
const NotificationsPage = lazy(() => import('@/features/notifications/NotificationsPage').then(m => ({ default: m.NotificationsPage })))
const SchoolSettingsPage = lazy(() => import('@/features/organization/SchoolSettingsPage').then(m => ({ default: m.SchoolSettingsPage })))
const UsersPage = lazy(() => import('@/features/admin/UsersPage').then(m => ({ default: m.UsersPage })))
const StoragePage = lazy(() => import('@/features/admin/StoragePage').then(m => ({ default: m.StoragePage })))
const TemplatesPage = lazy(() => import('@/features/admin/OperationsPages').then(m => ({ default: m.TemplatesPage })))
const JobsPage = lazy(() => import('@/features/admin/OperationsPages').then(m => ({ default: m.JobsPage })))
const AuditPage = lazy(() => import('@/features/admin/OperationsPages').then(m => ({ default: m.AuditPage })))
const SystemPage = lazy(() => import('@/features/admin/OperationsPages').then(m => ({ default: m.SystemPage })))
import { REVIEW_QUEUE_STATUSES } from '@/lib/status'
import { NotFoundPage, RequireAuth, RequireRole, RouteErrorPage } from '@/routes/system'

export function createQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 10_000,
        refetchOnWindowFocus: false,
        // Never retry authorization or not-found answers; they will not change on retry.
        retry: (count, error) => !(error instanceof ApiError && error.status >= 400 && error.status < 500) && count < 2,
      },
    },
  })
}

function Root() {
  return <Outlet />
}

/** Keeps the shell on screen while the next route's chunk loads.
 *
 * Placed INSIDE AppShell rather than around the router: a boundary above the shell would
 * blank the whole page on every navigation, which reads as a crash rather than a load.
 */
function SuspendedOutlet() {
  return (
    <Suspense
      fallback={
        <output aria-live="polite" className="flex min-h-64 items-center justify-center p-8 text-sm text-muted-foreground">
          Loading…
        </output>
      }
    >
      <Outlet />
    </Suspense>
  )
}

export const routes = [
  {
    element: <Root />,
    errorElement: <RouteErrorPage />,
    children: [
      { path: '/login', element: <LoginPage /> },
      {
        element: <RequireAuth />,
        children: [
          {
            element: <AppShell />,
            errorElement: <RouteErrorPage />,
            children: [{
              element: <SuspendedOutlet />,
              errorElement: <RouteErrorPage />,
              children: [
              { index: true, element: <Navigate to="/dashboard" replace /> },
              { path: '/dashboard', element: <DashboardPage /> },
              { path: '/candidates', element: <CandidatesPage /> },
              { path: '/candidates/:id', element: <CandidateDetailPage /> },
              {
                path: '/interviews',
                element: (
                  <RequireRole roles={['administrator', 'interviewer']}>
                    <InterviewListPage title="Interviews" description="Interviews assigned to you, with their recording and review status." />
                  </RequireRole>
                ),
              },
              { path: '/interviews/:id', element: <InterviewWorkspace /> },
              {
                path: '/reviews',
                element: (
                  <RequireRole roles={['administrator', 'reviewer', 'principal']}>
                    <InterviewListPage title="Review queue" description="Interviews submitted by interviewers for principal review." statuses={[...REVIEW_QUEUE_STATUSES, 'finalized']} />
                  </RequireRole>
                ),
              },
              // Every signed-in role has an inbox; the server scopes it to the caller.
              { path: '/notifications', element: <NotificationsPage /> },
              { path: '/school/settings', element: <RequireRole roles={['administrator']}><SchoolSettingsPage /></RequireRole> },
              { path: '/admin/users', element: <RequireRole roles={['administrator']}><UsersPage /></RequireRole> },
              { path: '/admin/storage', element: <RequireRole roles={['administrator']}><StoragePage /></RequireRole> },
              { path: '/admin/templates', element: <RequireRole roles={['administrator']}><TemplatesPage /></RequireRole> },
              { path: '/admin/jobs', element: <RequireRole roles={['administrator']}><JobsPage /></RequireRole> },
              { path: '/admin/audit', element: <RequireRole roles={['administrator']}><AuditPage /></RequireRole> },
              { path: '/admin/system', element: <RequireRole roles={['administrator']}><SystemPage /></RequireRole> },
              { path: '*', element: <NotFoundPage /> },
              ],
            }],
          },
        ],
      },
    ],
  },
]

const router = createBrowserRouter(routes)
const queryClient = createQueryClient()

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <TooltipProvider>
          <RouterProvider router={router} />
          <Toaster richColors position="top-right" />
        </TooltipProvider>
      </AuthProvider>
    </QueryClientProvider>
  )
}
