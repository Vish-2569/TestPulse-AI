import { NavLink } from 'react-router'
import { repoPath, TABS } from '../navigation'

/** NavLink sets aria-current="page" on the active tab; the styling mirrors it. */
export function NavTabs({ repoId }: { repoId: string }) {
  return (
    <nav aria-label="Repository sections" className="border-t border-slate-200">
      <ul className="-mb-px flex gap-1 overflow-x-auto px-4 sm:px-6">
        {TABS.map((tab) => (
          <li key={tab.label} className="shrink-0">
            <NavLink
              to={repoPath(repoId, tab.segment)}
              end={tab.segment === ''}
              className={({ isActive }) =>
                `inline-block border-b-2 px-3 py-2.5 text-sm font-medium ${
                  isActive
                    ? 'border-indigo-600 text-indigo-700'
                    : 'border-transparent text-slate-600 hover:border-slate-300 hover:text-slate-900'
                }`
              }
            >
              {tab.label}
            </NavLink>
          </li>
        ))}
      </ul>
    </nav>
  )
}
