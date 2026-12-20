import { useParams } from 'react-router'
import { EmptyState } from '../components/EmptyState'
import { PagePlaceholder } from './PagePlaceholder'

export function OverviewPage() {
  return <PagePlaceholder title="Overview" />
}

export function FailuresPage() {
  return <PagePlaceholder title="Failure groups" />
}

export function FailureGroupPage() {
  const { groupId } = useParams()
  return (
    <PagePlaceholder title={`Failure group #${groupId}`}>
      <EmptyState title="Coming soon" hint="Occurrences and analysis for this group will appear here." />
    </PagePlaceholder>
  )
}

export function FlakyPage() {
  return <PagePlaceholder title="Flaky tests" />
}

export function RunsPage() {
  return <PagePlaceholder title="Runs" />
}
