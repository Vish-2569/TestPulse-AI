import { describe, expect, test } from 'vitest'
import type { FlakyEvidence } from '../../api/client'
import { makeTestDetail } from '../../test/flakyFixtures'
import {
  compactVariantNames,
  explainVerdict,
  passRateCounts,
  resultsExplanation,
  runsWithFailure,
  sameCommitSummary,
  shortVariantNames,
  windowNote,
} from './evidenceText'

const base = makeTestDetail(51).evidence

function evidence(overrides: Partial<FlakyEvidence>): FlakyEvidence {
  return { ...base, ...overrides }
}

describe('explainVerdict', () => {
  test('flaky: one sentence per mixed commit plus the flips', () => {
    expect(explainVerdict(makeTestDetail(21).evidence)).toEqual([
      'Passed and failed on the same commit 219b7e9 (2 passed, 1 failed)',
      'Result flipped 4 times in 17 runs (flip rate 25%; threshold 10%)',
    ])
  })

  test('flaky by flips alone has no same-commit sentence', () => {
    const flips = evidence({ state: 'flaky', flips: 1, runs: 6, flip_rate: 0.2 })
    expect(explainVerdict(flips)).toEqual(['Result flipped 1 time in 6 runs (flip rate 20%; threshold 10%)'])
  })

  test('failing', () => {
    expect(explainVerdict(makeTestDetail(50).evidence)).toEqual([
      'Failed in each of the last 3 runs on main',
      '10 of 10 runs had a failure, never passing and failing on the same commit',
    ])
  })

  test('insufficient data with and without runs', () => {
    expect(explainVerdict(makeTestDetail(52).evidence)).toEqual(['Only 3 runs; at least 5 are needed'])
    expect(explainVerdict(evidence({ state: 'insufficient_data', runs: 1 }))).toEqual([
      'Only 1 run; at least 5 are needed',
    ])
    expect(explainVerdict(evidence({ state: 'insufficient_data', runs: 0 }))).toEqual([
      'No runs on main yet; at least 5 are needed',
    ])
  })

  test('stable with and without flips', () => {
    expect(explainVerdict(makeTestDetail(51).evidence)).toEqual(['Same result in all 20 runs on main'])
    expect(explainVerdict(evidence({ flips: 1, runs: 20, flip_rate: 1 / 19 }))).toEqual([
      'Result flipped 1 time in 20 runs (flip rate 5%; threshold 10%), never on the same commit',
      'Flaky needs at least 2 flips, 2 failures and a flip rate of 10%',
    ])
  })

  test('the window note names the window and branch', () => {
    expect(windowNote(base)).toBe('Based on the last 30 runs with test results on main.')
  })
})

describe('runs vs results', () => {
  test('failure counts are run-based', () => {
    expect(runsWithFailure(8, 19)).toBe('8 of 19 runs had a failure')
    expect(runsWithFailure(0, 1)).toBe('0 of 1 run had a failure')
  })

  test('variant names drop the words they share', () => {
    const real = ['test-results-py3.11', 'test-results-py3.12']
    expect(shortVariantNames(real)).toEqual({ 'test-results-py3.11': 'py3.11', 'test-results-py3.12': 'py3.12' })
    expect(compactVariantNames(real)).toEqual({ 'test-results-py3.11': '3.11', 'test-results-py3.12': '3.12' })
    // A single variant keeps its last word; different prefixes are kept.
    expect(shortVariantNames(['test-results-py3.11'])).toEqual({ 'test-results-py3.11': 'py3.11' })
    expect(compactVariantNames(['py3.11', 'node20'])).toEqual({ 'py3.11': 'py3.11', node20: 'node20' })
    expect(compactVariantNames(['py3.11'])).toEqual({ 'py3.11': 'py3.11' })
  })

  const variant = (name: string) => ({ variant: name, total: 0, passed: 0, failed: 0, error: 0, skipped: 0, pass_rate: null })

  test('the pass rate explanation uses the real variant and run counts', () => {
    const detail = makeTestDetail(21, {
      total: 38,
      run_count: 19,
      passed: 29,
      failed: 9,
      error: 0,
      by_variant: [variant('test-results-py3.11'), variant('test-results-py3.12')],
    })
    expect(passRateCounts(detail)).toBe('29 of 38 results passed')
    expect(resultsExplanation(detail)).toBe(
      'Each run tests 2 variants (e.g. py3.11 and py3.12), so 19 runs give 38 results.',
    )
    const three = { ...detail, total: 57, by_variant: [variant('test-results-py3.10'), ...detail.by_variant] }
    expect(resultsExplanation(three)).toBe('Each run tests 3 variants (e.g. py3.10 and py3.11), so 19 runs give 57 results.')
    const uneven = { ...detail, total: 37 }
    expect(resultsExplanation(uneven)).toBe('Runs test up to 2 variants (e.g. py3.11 and py3.12), so 19 runs gave 37 results.')
    const single = { ...detail, total: 19, by_variant: [variant('py3.12')] }
    expect(resultsExplanation(single)).toBe('Each run tests 1 variant (py3.12), so 19 runs give 19 results.')
    const skipped = { ...detail, skipped: 2 }
    expect(resultsExplanation(skipped)).toBe(
      "Each run tests 2 variants (e.g. py3.11 and py3.12), so 19 runs give 38 results. Skipped results don't count towards the pass rate.",
    )
  })

  test('same-commit counts say results on runs', () => {
    const [commit] = makeTestDetail(21).evidence.same_commit
    expect(sameCommitSummary(commit)).toBe('3 results on 2 runs: 2 passed, 1 failed')
  })
})
