import { Link, Outlet, useOutletContext, useParams } from 'react-router'
import type { Repo } from '../api/client'
import { useRepos } from '../api/hooks'
import { EmptyState } from '../components/EmptyState'
import { ErrorState } from '../components/ErrorState'
import { LoadingState } from '../components/LoadingState'

/** Resolves :repoId against the connected repositories before rendering a repository page. */
export function RepoRoute() {
  const repos = useRepos()
  const { repoId } = useParams()
  if (repos.isPending) return <LoadingState label="Loading repository…" />
  if (repos.isError) {
    return <ErrorState title="Could not load repositories" error={repos.error} onRetry={() => void repos.refetch()} />
  }
  const repo = repos.data.find((item) => String(item.id) === repoId)
  if (!repo) {
    return (
      <EmptyState
        title="Repository not found"
        hint={`No connected repository has id ${repoId}.`}
        action={
          <Link to="/" className="text-sm font-medium text-indigo-700 underline">
            Go to the first repository
          </Link>
        }
      />
    )
  }
  return <Outlet context={repo} />
}

export function useRepo(): Repo {
  return useOutletContext<Repo>()
}
