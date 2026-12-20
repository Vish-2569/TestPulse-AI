import { Link, useLocation } from 'react-router'
import { currentTab, repoPath, TABS } from '../navigation'

/** The active tab (detail pages count as their list tab) gets aria-current="page" and matching styles. */
export function NavTabs({ repoId }: { repoId: string }) {
  const active = currentTab(useLocation().pathname)
  return (
    <nav aria-label="Repository sections" className="border-t border-slate-200">
      <ul className="-mb-px flex gap-1 overflow-x-auto px-4 sm:px-6">
        {TABS.map((tab) => (
          <li key={tab.label} className="shrink-0">
            <Link
              to={repoPath(repoId, tab.segment)}
              aria-current={active === tab.segment ? 'page' : undefined}
              className={`inline-block border-b-2 px-3 py-2.5 text-sm font-medium ${
                active === tab.segment
                  ? 'border-indigo-600 text-indigo-700'
                  : 'border-transparent text-slate-600 hover:border-slate-300 hover:text-slate-900'
              }`}
            >
              {tab.label}
            </Link>
          </li>
        ))}
      </ul>
    </nav>
  )
}
