import { useLocation, useNavigate, useParams } from 'react-router'
import { useRepos } from '../api/hooks'
import { currentTab, repoPath } from '../navigation'

/** Switching repository keeps the current tab (a detail page falls back to its list tab). */
export function RepoSelector() {
  const repos = useRepos()
  const { repoId = '' } = useParams()
  const { pathname } = useLocation()
  const navigate = useNavigate()

  if (repos.isError) {
    return <p className="text-sm text-red-700">Repositories unavailable</p>
  }

  const known = repos.data?.some((repo) => String(repo.id) === repoId)
  return (
    <div className="flex min-w-0 items-center gap-2">
      <label htmlFor="repo-select" className="text-sm font-medium text-slate-700">
        Repository
      </label>
      <select
        id="repo-select"
        value={known ? repoId : ''}
        disabled={repos.isPending || !repos.data?.length}
        onChange={(event) => void navigate(repoPath(event.target.value, currentTab(pathname)))}
        className="min-w-0 max-w-56 truncate rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm text-slate-900 disabled:bg-slate-100 disabled:text-slate-500"
      >
        <option value="" disabled>
          {repos.isPending ? 'Loading…' : repos.data?.length ? 'Select…' : 'None connected'}
        </option>
        {repos.data?.map((repo) => (
          <option key={repo.id} value={repo.id}>
            {repo.owner}/{repo.name}
          </option>
        ))}
      </select>
    </div>
  )
}
