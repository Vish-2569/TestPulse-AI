import type { RouteObject } from 'react-router'
import { AppLayout } from './layout/AppLayout'
import { HomePage } from './pages/HomePage'
import { NotFoundPage } from './pages/NotFoundPage'
import { OverviewPage } from './pages/overview/OverviewPage'
import { FailureGroupPage } from './pages/failures/FailureGroupPage'
import { FailuresPage } from './pages/failures/FailuresPage'
import { FlakyPage } from './pages/flaky/FlakyPage'
import { TestPage } from './pages/flaky/TestPage'
import { RunPage } from './pages/runs/RunPage'
import { RunsPage } from './pages/runs/RunsPage'
import { RepoRoute } from './pages/RepoRoute'

/** Shared by the browser router (main.tsx) and memory routers in tests. */
export const routes: RouteObject[] = [
  {
    path: '/',
    element: <AppLayout />,
    children: [
      { index: true, element: <HomePage /> },
      {
        path: 'repos/:repoId',
        element: <RepoRoute />,
        children: [
          { index: true, element: <OverviewPage /> },
          { path: 'failures', element: <FailuresPage /> },
          { path: 'failures/:groupId', element: <FailureGroupPage /> },
          { path: 'flaky', element: <FlakyPage /> },
          { path: 'tests/:testId', element: <TestPage /> },
          { path: 'runs', element: <RunsPage /> },
          { path: 'runs/:runId', element: <RunPage /> },
        ],
      },
      { path: '*', element: <NotFoundPage /> },
    ],
  },
]
