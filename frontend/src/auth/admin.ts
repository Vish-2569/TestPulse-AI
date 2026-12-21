import { createContext, useContext } from 'react'

export type Admin = {
  /** An admin session is active in this browser. */
  signedIn: boolean
  /** The server accepts admin sign-in (false: read-only server). */
  enabled: boolean
  openSignIn: () => void
}

export const AdminContext = createContext<Admin>({ signedIn: false, enabled: false, openSignIn: () => {} })

export function useAdmin(): Admin {
  return useContext(AdminContext)
}

export const READ_ONLY_NOTE = 'Admin actions are disabled on this server'
export const SIGN_IN_NOTE = 'Sign in as admin to make changes'
