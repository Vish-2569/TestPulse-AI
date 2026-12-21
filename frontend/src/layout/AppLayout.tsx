import { Link, Outlet, useParams } from 'react-router'
import { AdminControls } from '../auth/AdminControls'
import { AdminProvider } from '../auth/AdminProvider'
import { ApiStatus } from './ApiStatus'
import { NavTabs } from './NavTabs'
import { RepoSelector } from './RepoSelector'
import { WorkerBanner } from './WorkerBanner'

export function AppLayout() {
  const { repoId } = useParams()
  return (
    <AdminProvider>
    <div className="min-h-dvh bg-slate-50 text-slate-900">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-10 focus:rounded focus:bg-white focus:px-3 focus:py-2"
      >
        Skip to content
      </a>
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-6 gap-y-3 px-4 py-3 sm:px-6">
          <Link to="/" className="flex items-center gap-2 text-lg font-bold tracking-tight">
            <svg aria-hidden="true" viewBox="0 0 32 32" className="size-7 rounded-md bg-indigo-600 p-1 text-white">
              <path
                d="M2 17h7l4-12 6 22 4-12h7"
                fill="none"
                stroke="currentColor"
                strokeWidth="2.5"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
            TestPulse
          </Link>
          <RepoSelector />
          <div className="ml-auto flex flex-wrap items-center gap-3">
            <AdminControls />
            <ApiStatus />
          </div>
        </div>
        {repoId && (
          <div className="mx-auto max-w-6xl">
            <NavTabs repoId={repoId} />
          </div>
        )}
      </header>
      <WorkerBanner />
      <main id="main" tabIndex={-1} className="mx-auto max-w-6xl px-4 py-6 sm:px-6">
        <Outlet />
      </main>
    </div>
    </AdminProvider>
  )
}
