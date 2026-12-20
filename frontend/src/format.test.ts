import { describe, expect, test } from 'vitest'
import { formatDay, formatDuration, formatPercent, formatTestDuration, formatTimeAgo, MISSING } from './format'

describe('formatDuration', () => {
  test.each([
    [0, '0s'],
    [45, '45s'],
    [59.6, '1m'],
    [102, '1m 42s'],
    [120, '2m'],
    [150.4, '2m 30s'],
    [3600, '1h'],
    [3780, '1h 3m'],
  ])('%s s → %s', (seconds, expected) => {
    expect(formatDuration(seconds)).toBe(expected)
  })

  test.each([null, undefined, -1, Number.NaN])('%s → —', (value) => {
    expect(formatDuration(value)).toBe(MISSING)
  })
})

describe('formatPercent', () => {
  test('rounds to whole percent by default', () => {
    expect(formatPercent(2 / 3)).toBe('67%')
    expect(formatPercent(0)).toBe('0%')
    expect(formatPercent(1)).toBe('100%')
  })

  test('supports decimals and missing values', () => {
    expect(formatPercent(2 / 3, 1)).toBe('66.7%')
    expect(formatPercent(null)).toBe(MISSING)
  })
})

describe('formatTimeAgo', () => {
  const now = Date.parse('2026-12-20T12:00:00Z')
  const ago = (seconds: number) => new Date(now - seconds * 1000).toISOString()

  test.each([
    [10, 'just now'],
    [60, '1 min ago'],
    [5 * 60, '5 min ago'],
    [3 * 3600, '3 h ago'],
    [24 * 3600, '1 day ago'],
    [12 * 86_400, '12 days ago'],
  ])('%s s ago → %s', (seconds, expected) => {
    expect(formatTimeAgo(ago(seconds), now)).toBe(expected)
  })

  test('future times and bad input', () => {
    expect(formatTimeAgo(ago(-120), now)).toBe('just now')
    expect(formatTimeAgo(null, now)).toBe(MISSING)
    expect(formatTimeAgo('not a date', now)).toBe(MISSING)
  })
})

test('formatDay uses the UTC calendar day', () => {
  expect(formatDay('2026-12-14')).toBe('14 Dec')
  expect(formatDay('2026-01-01')).toBe('1 Jan')
})

test.each([
  [40, '0.04 s'],
  [5, '0.01 s'],
  [3, '< 0.01 s'],
  [0, '< 0.01 s'],
  [999, '1.00 s'],
  [1500, '1.5 s'],
  [75_000, '1m 15s'],
  [null, MISSING],
])('formatTestDuration(%s) → %s', (ms, expected) => {
  expect(formatTestDuration(ms)).toBe(expected)
})

