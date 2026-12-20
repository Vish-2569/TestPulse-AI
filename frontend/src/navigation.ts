import { matchPath } from 'react-router'

export type Tab = { label: string; segment: '' | 'failures' | 'flaky' | 'runs' }

export const TABS: readonly Tab[] = [
  { label: 'Overview', segment: '' },
  { label: 'Failures', segment: 'failures' },
  { label: 'Flaky tests', segment: 'flaky' },
  { label: 'Runs', segment: 'runs' },
]

export function repoPath(repoId: number | string, segment: Tab['segment'] = ''): string {
  return segment ? `/repos/${repoId}/${segment}` : `/repos/${repoId}`
}

/** The tab of the current URL; a detail page (e.g. one failure group) belongs to its list tab. */
export function currentTab(pathname: string): Tab['segment'] {
  const match = matchPath('/repos/:repoId/:segment/*', pathname)
  const segment = match?.params.segment
  return TABS.find((tab) => tab.segment && tab.segment === segment)?.segment ?? ''
}
