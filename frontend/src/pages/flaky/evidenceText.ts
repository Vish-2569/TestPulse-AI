import type { FlakyEvidence, FlakyState, TestDetail } from '../../api/client'
import { formatPercent } from '../../format'

export const FLAKINESS_EXPLANATION =
  'Flakiness score (0-100%) combines same-commit pass/fail evidence and how often the result flips between runs. It is not the failure rate.'

export const DETECTION_NOTE =
  'A test is marked flaky when it both passes and fails on the same commit, or when its result keeps flipping between runs on the default branch.'

export const STATE_LABELS: Record<FlakyState, string> = {
  flaky: 'Flaky',
  failing: 'Failing',
  stable: 'Stable',
  insufficient_data: 'Not enough data',
}

export function plural(count: number, one: string, many: string = `${one}s`): string {
  return `${count} ${count === 1 ? one : many}`
}

/** Run-level failure count: a run counts once however many of its variants failed. "8 of 19 runs had a failure". */
export function runsWithFailure(failures: number, runs: number): string {
  return `${failures} of ${plural(runs, 'run')} had a failure`
}

/** "Result flipped 4 times in 17 runs (flip rate 25%; threshold 10%)". */
function flipSentence(evidence: FlakyEvidence): string {
  return `Result flipped ${plural(evidence.flips, 'time')} in ${plural(evidence.runs, 'run')} (flip rate ${formatPercent(
    evidence.flip_rate ?? 0,
  )}; threshold ${formatPercent(evidence.thresholds.min_flip_rate)})`
}

/** Plain sentences explaining the verdict, built only from the scorer's evidence. */
export function explainVerdict(evidence: FlakyEvidence): string[] {
  const { thresholds, branch } = evidence
  switch (evidence.state) {
    case 'flaky': {
      const sentences = evidence.same_commit.map(
        (commit) =>
          `Passed and failed on the same commit ${commit.short_sha} (${commit.passed} passed, ${commit.failed} failed)`,
      )
      if (evidence.flips > 0) sentences.push(flipSentence(evidence))
      return sentences
    }
    case 'failing':
      return [
        `Failed in each of the last ${plural(thresholds.failing_streak, 'run')} on ${branch}`,
        `${runsWithFailure(evidence.failures, evidence.runs)}, never passing and failing on the same commit`,
      ]
    case 'insufficient_data':
      return [
        evidence.runs === 0
          ? `No runs on ${branch} yet; at least ${thresholds.min_runs} are needed`
          : `Only ${plural(evidence.runs, 'run')}; at least ${thresholds.min_runs} are needed`,
      ]
    case 'stable':
      return evidence.flips === 0
        ? [`Same result in all ${plural(evidence.runs, 'run')} on ${branch}`]
        : [
            `${flipSentence(evidence)}, never on the same commit`,
            `Flaky needs at least ${plural(thresholds.min_flips, 'flip')}, ${plural(
              thresholds.min_failures,
              'failure',
            )} and a flip rate of ${formatPercent(thresholds.min_flip_rate)}`,
          ]
  }
}

export function windowNote(evidence: FlakyEvidence): string {
  return `Based on the last ${plural(evidence.thresholds.window_runs, 'run')} with test results on ${evidence.branch}.`
}

const SEPARATOR = /(?<=[-_ /])/

/**
 * Drops the leading words every variant shares, keeping at least the last word:
 * "test-results-py3.11", "test-results-py3.12" → "py3.11", "py3.12".
 */
export function shortVariantNames(variants: string[]): Record<string, string> {
  const words = variants.map((variant) => variant.split(SEPARATOR))
  const shortest = Math.min(...words.map((parts) => parts.length))
  let shared = 0
  while (shared < shortest - 1 && words.every((parts) => parts[shared] === words[0][shared])) shared += 1
  return Object.fromEntries(variants.map((variant, index) => [variant, words[index].slice(shared).join('')]))
}

/** Even shorter labels for inline use: also drops shared leading letters, "py3.11" → "3.11". */
export function compactVariantNames(variants: string[]): Record<string, string> {
  const short = shortVariantNames(variants)
  const names = Object.values(short)
  const letters = names.map((name) => /^[a-z]+(?=\d)/i.exec(name)?.[0] ?? '')
  const prefix = letters[0]
  if (names.length < 2 || !prefix || letters.some((value) => value !== prefix)) return short
  return Object.fromEntries(Object.entries(short).map(([variant, name]) => [variant, name.slice(prefix.length)]))
}

function listNames(names: string[]): string {
  return names.length === 1 ? names[0] : `${names[0]} and ${names[1]}`
}

/** "29 of 38 results passed": the pass rate counts results (one per variant per run), not runs. */
export function passRateCounts(test: TestDetail): string {
  const executed = test.passed + test.failed + test.error
  return `${test.passed} of ${plural(executed, 'result')} passed`
}

/** "Each run tests 2 variants (e.g. py3.11 and py3.12), so 19 runs give 38 results." */
export function resultsExplanation(test: TestDetail): string {
  const variants = test.by_variant.map((stats) => stats.variant)
  const short = shortVariantNames(variants)
  const examples = listNames(variants.slice(0, 2).map((variant) => short[variant]))
  const runs = plural(test.run_count, 'run')
  const results = plural(test.total, 'result')
  let sentence: string
  if (variants.length <= 1) {
    sentence =
      variants.length === 1
        ? `Each run tests 1 variant (${examples}), so ${runs} give ${results}.`
        : `${runs} gave ${results}.`
  } else if (test.total === test.run_count * variants.length) {
    sentence = `Each run tests ${variants.length} variants (e.g. ${examples}), so ${runs} give ${results}.`
  } else {
    sentence = `Runs test up to ${variants.length} variants (e.g. ${examples}), so ${runs} gave ${results}.`
  }
  return test.skipped > 0 ? `${sentence} Skipped results don't count towards the pass rate.` : sentence
}

/** "12 results on 6 runs: 5 passed, 7 failed". */
export function sameCommitSummary(commit: FlakyEvidence['same_commit'][number]): string {
  return `${plural(commit.passed + commit.failed, 'result')} on ${plural(commit.runs.length, 'run')}: ${
    commit.passed
  } passed, ${commit.failed} failed`
}
