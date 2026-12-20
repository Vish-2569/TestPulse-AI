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

export function testPath(repoId: number | string, testId: number | string): string {
  return `/repos/${repoId}/tests/${testId}`
}

export function runPath(repoId: number | string, runId: number | string): string {
  return `/repos/${repoId}/runs/${runId}`
}

export function groupPath(repoId: number | string, groupId: number | string): string {
  return `/repos/${repoId}/failures/${groupId}`
}

/**
 * The tab of the current URL. A detail page belongs to its list tab: a failure group to
 * Failures, a test page to Flaky tests.
 */
export function currentTab(pathname: string): Tab['segment'] {
  const match = matchPath('/repos/:repoId/:segment/*', pathname)
  const segment = match?.params.segment === 'tests' ? 'flaky' : match?.params.segment
  return TABS.find((tab) => tab.segment && tab.segment === segment)?.segment ?? ''
}
