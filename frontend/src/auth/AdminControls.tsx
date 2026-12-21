import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from '../api/client'
import { useAuth } from '../api/hooks'
import { queryKeys } from '../api/queryKeys'
import { READ_ONLY_NOTE, useAdmin } from './admin'

/** Header controls: "Admin sign in", or the signed-in state with "Sign out". */
export function AdminControls() {
  const auth = useAuth()
  const admin = useAdmin()
  const queryClient = useQueryClient()
  const logout = useMutation({
    mutationFn: () => api.auth.logout(),
    onSettled: () => queryClient.invalidateQueries({ queryKey: queryKeys.auth }),
  })
  const button =
    'rounded-md border border-slate-300 bg-white px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50'

  if (auth.isPending || auth.isError) return null
  if (!admin.enabled) {
    return (
      <span className="text-xs text-slate-500" title={READ_ONLY_NOTE}>
        Read-only
      </span>
    )
  }
  if (admin.signedIn) {
    return (
      <span className="inline-flex items-center gap-2 text-xs text-slate-600">
        <span>Signed in as admin</span>
        <button type="button" onClick={() => logout.mutate()} disabled={logout.isPending} className={button}>
          Sign out
        </button>
      </span>
    )
  }
  return (
    <button type="button" onClick={admin.openSignIn} className={button}>
      Admin sign in
    </button>
  )
}
