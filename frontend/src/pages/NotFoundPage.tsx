import { Link } from 'react-router'
import { EmptyState } from '../components/EmptyState'

export function NotFoundPage() {
  return (
    <section aria-labelledby="page-title" className="space-y-4">
      <h1 id="page-title" className="text-2xl font-semibold tracking-tight">
        Page not found
      </h1>
      <EmptyState
        title="There is nothing at this address"
        action={
          <Link to="/" className="text-sm font-medium text-indigo-700 underline">
            Back to home
          </Link>
        }
      />
    </section>
  )
}
