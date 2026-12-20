import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test, vi } from 'vitest'
import { ApiError } from '../api/client'
import { EmptyState } from './EmptyState'
import { ErrorState } from './ErrorState'
import { LoadingState } from './LoadingState'
import { StatusBadge, type Status } from './StatusBadge'

test('StatusBadge always shows a text label', () => {
  const statuses: Status[] = ['passing', 'failing', 'flaky', 'unknown']
  render(
    <>
      {statuses.map((status) => (
        <StatusBadge key={status} status={status} />
      ))}
    </>,
  )
  for (const label of ['Passing', 'Failing', 'Flaky', 'Unknown']) {
    expect(screen.getByText(label)).toBeInTheDocument()
  }
})

test('ErrorState shows the API message and calls onRetry', async () => {
  const onRetry = vi.fn()
  render(<ErrorState error={new ApiError('Cannot reach the API', { status: 0, kind: 'network' })} onRetry={onRetry} />)
  expect(screen.getByRole('alert')).toHaveTextContent('Cannot reach the API')
  await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
  expect(onRetry).toHaveBeenCalledOnce()
})

test('ErrorState without onRetry has no button', () => {
  render(<ErrorState error={new Error('bug')} />)
  expect(screen.queryByRole('button')).not.toBeInTheDocument()
})

test('EmptyState and LoadingState are announced', () => {
  render(
    <>
      <EmptyState title="Nothing here" hint="Try later" />
      <LoadingState label="Loading runs…" />
    </>,
  )
  expect(screen.getByRole('heading', { name: 'Nothing here' })).toBeInTheDocument()
  expect(screen.getByText('Try later')).toBeInTheDocument()
  expect(screen.getByRole('status')).toHaveTextContent('Loading runs…')
})
