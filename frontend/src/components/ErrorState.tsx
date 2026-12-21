import { useState } from 'react'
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

/** "Request ID: <id>" with a copy button, so a failure can be matched to the server log. */
function RequestId({ id }: { id: string }) {
  const [copied, setCopied] = useState(false)
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(id)
      setCopied(true)
    } catch {
      setCopied(false)
    }
  }
  return (
    <p className="mt-2 flex flex-wrap items-center gap-2 text-xs text-red-700">
      <span>
        Request ID: <code className="font-mono select-all">{id}</code>
      </span>
      <button
        type="button"
        onClick={() => void copy()}
        aria-label="Copy request ID"
        className="rounded border border-red-300 bg-white px-1.5 py-0.5 font-medium text-red-800 hover:bg-red-100"
      >
        {copied ? 'Copied' : 'Copy'}
      </button>
    </p>
  )
}

export function ErrorState({ error, onRetry, title = 'Could not load data' }: ErrorStateProps) {
  const requestId = error instanceof ApiError ? error.requestId : null
  return (
    <div role="alert" className="rounded-lg border border-red-200 bg-red-50 p-4 text-sm">
      <p className="font-semibold text-red-800">
        <span aria-hidden="true">⚠ </span>
        {title}
      </p>
      <p className="mt-1 text-red-700">{describe(error)}</p>
      {requestId && <RequestId id={requestId} />}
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
