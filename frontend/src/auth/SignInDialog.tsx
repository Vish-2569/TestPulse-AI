import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useId, useRef, type FormEvent, type KeyboardEvent } from 'react'
import { api, ApiError } from '../api/client'
import { queryKeys } from '../api/queryKeys'

function waitText(seconds: number | null): string {
  if (!seconds) return 'a few minutes'
  if (seconds < 60) return `${seconds} seconds`
  const minutes = Math.ceil(seconds / 60)
  return minutes === 1 ? '1 minute' : `${minutes} minutes`
}

export function signInError(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 401) return 'Invalid credentials'
    if (error.status === 429) return `Too many sign-in attempts. Try again in ${waitText(error.retryAfter)}.`
    if (error.status === 403) return error.message
  }
  return `Could not sign in: ${error instanceof Error ? error.message : 'unknown error'}`
}

/**
 * The admin password goes from the (uncontrolled) input straight into the request and the
 * field is cleared at once: it is never kept in React state or stored in the browser.
 */
export function SignInDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const titleId = useId()
  const inputRef = useRef<HTMLInputElement>(null)
  const queryClient = useQueryClient()
  const login = useMutation({
    mutationFn: (password: string) => api.auth.login(password),
    onSuccess: (state) => {
      queryClient.setQueryData(queryKeys.auth, state)
      void queryClient.invalidateQueries({ queryKey: queryKeys.auth })
      onClose()
    },
  })

  useEffect(() => {
    if (!open) return
    login.reset()
    const previous = document.activeElement as HTMLElement | null
    inputRef.current?.focus()
    return () => previous?.focus()
    // login.reset is stable; re-run only when the dialog opens or closes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open])

  if (!open) return null

  const submit = (event: FormEvent) => {
    event.preventDefault()
    const input = inputRef.current
    if (!input || !input.value || login.isPending) return
    const password = input.value
    input.value = ''
    login.mutate(password)
  }
  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key === 'Escape' && !login.isPending) {
      event.stopPropagation()
      onClose()
    }
  }

  return (
    <div className="fixed inset-0 z-30 flex items-center justify-center bg-slate-900/40 p-4" onKeyDown={onKeyDown}>
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className="w-full max-w-sm rounded-lg border border-slate-200 bg-white p-5 shadow-xl"
      >
        <h2 id={titleId} className="text-lg font-semibold text-slate-900">
          Admin sign in
        </h2>
        <form onSubmit={submit} className="mt-4 space-y-3">
          <div className="flex flex-col gap-1">
            <label htmlFor={`${titleId}-password`} className="text-sm font-medium text-slate-700">
              Password
            </label>
            <input
              ref={inputRef}
              id={`${titleId}-password`}
              type="password"
              name="password"
              autoComplete="current-password"
              required
              className="rounded-md border border-slate-300 px-3 py-2 text-sm"
            />
          </div>
          {login.isError && (
            <p role="alert" className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800">
              {signInError(login.error)}
            </p>
          )}
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={onClose}
              disabled={login.isPending}
              className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={login.isPending}
              className="rounded-md bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-60"
            >
              {login.isPending ? 'Signing in…' : 'Sign in'}
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}
