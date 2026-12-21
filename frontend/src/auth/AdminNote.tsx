import { READ_ONLY_NOTE, SIGN_IN_NOTE, useAdmin } from './admin'

/** Shown where an admin-only button would be. */
export function AdminNote() {
  const admin = useAdmin()
  if (!admin.enabled) {
    return <p className="text-sm text-slate-600">{READ_ONLY_NOTE}</p>
  }
  return (
    <p className="text-sm text-slate-600">
      {SIGN_IN_NOTE}.{' '}
      <button type="button" onClick={admin.openSignIn} className="font-medium text-indigo-700 underline">
        Sign in
      </button>
    </p>
  )
}
