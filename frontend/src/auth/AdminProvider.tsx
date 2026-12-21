import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react'
import { UNAUTHORIZED_EVENT } from '../api/client'
import { useAuth } from '../api/hooks'
import { queryKeys } from '../api/queryKeys'
import { AdminContext } from './admin'
import { SignInDialog } from './SignInDialog'

/** Admin state for the whole app; any 401 from an action opens the sign-in dialog. */
export function AdminProvider({ children }: { children: ReactNode }) {
  const auth = useAuth()
  const queryClient = useQueryClient()
  const [open, setOpen] = useState(false)
  const openSignIn = useCallback(() => setOpen(true), [])

  useEffect(() => {
    const onUnauthorized = () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.auth })
      setOpen(true)
    }
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized)
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized)
  }, [queryClient])

  const value = useMemo(
    () => ({
      signedIn: auth.data?.authenticated ?? false,
      enabled: auth.data?.admin_enabled ?? false,
      openSignIn,
    }),
    [auth.data, openSignIn],
  )
  return (
    <AdminContext.Provider value={value}>
      {children}
      <SignInDialog open={open} onClose={() => setOpen(false)} />
    </AdminContext.Provider>
  )
}
