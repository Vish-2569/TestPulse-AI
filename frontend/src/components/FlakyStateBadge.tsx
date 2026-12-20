import type { FlakyState } from '../api/client'
import { STATE_LABELS } from '../pages/flaky/evidenceText'
import { StatusBadge, type Status } from './StatusBadge'

const STATUS: Record<FlakyState, Status> = {
  flaky: 'flaky',
  failing: 'failing',
  stable: 'passing',
  insufficient_data: 'unknown',
}

/** A flakiness verdict as a badge with a text label (Flaky, Failing, Stable, Not enough data). */
export function FlakyStateBadge({ state }: { state: FlakyState }) {
  return <StatusBadge status={STATUS[state]} label={STATE_LABELS[state]} />
}
