import { ApiError } from '../api/client'

type ErrorStateProps = {
  error: unknown
  onRetry?: () => void
  title?: string
}

function describe(error: unknown): string {
  if (error instanceof ApiError) {
    const status = `HTTP ${error.status}`
    return error.kind === 'http' && !error.message.includes(status)
      ? `${error.message} (${status})`
      : error.message
  }
  return error instanceof Error ? error.message : 'Something went wrong.'
}

export function ErrorState({ error, onRetry, title = 'Could not load data' }: ErrorStateProps) {
  return (
    <div role="alert" className="rounded-lg border border-red-200 bg-red-50 p-4 text-sm">
      <p className="font-semibold text-red-800">
        <span aria-hidden="true">⚠ </span>
        {title}
      </p>
      <p className="mt-1 text-red-700">{describe(error)}</p>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="mt-3 rounded-md border border-red-300 bg-white px-3 py-1.5 font-medium text-red-800 hover:bg-red-100"
        >
          Retry
        </button>
      )}
    </div>
  )
}
