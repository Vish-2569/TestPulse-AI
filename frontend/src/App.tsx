import { useQuery } from '@tanstack/react-query'
import { fetchHealth } from './api/client'

function ApiStatus() {
  const health = useQuery({
    queryKey: ['health'],
    queryFn: fetchHealth,
    retry: false,
  })

  return (
    <section
      aria-labelledby="api-title"
      className="rounded-2xl border border-slate-200 bg-white p-6 shadow-lg shadow-slate-200/50"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-4">
        <h2 id="api-title" className="font-semibold">API status</h2>
        <code className="text-xs text-slate-500">GET /api/health</code>
      </div>
      <div role="status" className="mt-4 flex min-h-10 items-center justify-between gap-3 text-sm font-medium">
        {health.isPending ? (
          <span className="text-slate-600">Checking API...</span>
        ) : health.isError ? (
          <>
            <span className="flex items-center gap-2 text-red-700">
              <span className="size-2 rounded-full bg-red-500" />
              API offline
            </span>
            <button
              type="button"
              onClick={() => void health.refetch()}
              className="cursor-pointer rounded-lg bg-slate-900 px-4 py-2 text-white hover:bg-slate-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
            >
              Retry
            </button>
          </>
        ) : (
          <span className="flex items-center gap-2 text-green-700">
            <span className="size-2 rounded-full bg-green-500" />
            API online · v{health.data.version}
          </span>
        )}
      </div>
    </section>
  )
}

export default function App() {
  return (
    <main className="grid min-h-dvh place-items-center bg-slate-50 px-5 py-12 text-slate-900">
      <div className="w-full max-w-md space-y-8">
        <header className="text-center">
          <h1 className="flex items-center justify-center gap-3 text-4xl font-bold tracking-tight">
            <svg
              aria-hidden="true"
              viewBox="0 0 32 32"
              className="size-11 rounded-xl bg-indigo-600 p-1.5 text-white"
            >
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
          </h1>
          <p className="mt-3 text-slate-600">CI failure triage and flaky-test detection</p>
        </header>
        <ApiStatus />
      </div>
    </main>
  )
}
