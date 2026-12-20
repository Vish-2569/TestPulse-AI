import type { ReactNode } from 'react'
import { EmptyState } from '../components/EmptyState'
import { useRepo } from './RepoRoute'

/** Shared shell for repository pages that are not built yet. */
export function PagePlaceholder({ title, children }: { title: string; children?: ReactNode }) {
  const repo = useRepo()
  return (
    <section aria-labelledby="page-title" className="space-y-4">
      <div>
        <h1 id="page-title" className="text-2xl font-semibold tracking-tight">
          {title}
        </h1>
        <p className="text-sm text-slate-600">
          {repo.owner}/{repo.name}
        </p>
      </div>
      {children ?? <EmptyState title="Coming soon" hint="This view is part of the next dashboard step." />}
    </section>
  )
}
