import { Navigate } from 'react-router'
import { useRepos } from '../api/hooks'
import { EmptyState } from '../components/EmptyState'
import { ErrorState } from '../components/ErrorState'
import { LoadingState } from '../components/LoadingState'
import { repoPath } from '../navigation'

/** "/" opens the first repository, or explains that none is connected yet. */
export function HomePage() {
  const repos = useRepos()
  if (repos.isPending) return <LoadingState label="Loading repositories…" />
  if (repos.isError) {
    return <ErrorState title="Could not load repositories" error={repos.error} onRetry={() => void repos.refetch()} />
  }
  const [first] = repos.data
  if (!first) {
    return (
      <EmptyState
        title="No repositories"
        hint={
          <>
            Connect a GitHub repository through the API (<code>POST /api/repos</code>) to start collecting CI
            results.
          </>
        }
      />
    )
  }
  return <Navigate to={repoPath(first.id)} replace />
}
