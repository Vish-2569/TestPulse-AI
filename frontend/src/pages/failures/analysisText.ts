import type { Analysis, Category } from '../../api/client'

/** Human labels for every category; Record<Category, …> makes the list exhaustive at compile time. */
export const CATEGORY_LABELS: Record<Category, string> = {
  test_assertion: 'Test assertion',
  dependency: 'Dependency',
  build_or_compile: 'Build or compile',
  timeout: 'Timeout',
  infrastructure: 'Infrastructure',
  configuration: 'Configuration',
  suspected_flaky: 'Suspected flaky',
  unknown: 'Unknown',
}

export const CATEGORIES = Object.keys(CATEGORY_LABELS) as Category[]

export function categoryLabel(category: string | null | undefined): string {
  return (category && CATEGORY_LABELS[category as Category]) || (category ?? 'Not categorised')
}

export function trustLabel(status: Analysis['status']): string {
  return status === 'verified' ? 'Evidence checked' : 'Check before acting'
}

/** Validator warnings in plain words; unknown codes are shown as they are. */
export function translateWarning(warning: string): string {
  const [code, ...rest] = warning.split(':')
  const detail = rest.join(':')
  switch (code) {
    case 'ungrounded_reference':
      return `Mentions ${detail}, which is not in the evidence`
    case 'evidence_weak':
      return 'The cited lines are not error lines'
    case 'category_mismatch':
      return "The category doesn't match the error text"
    case 'evidence_partly_invalid':
      return "Some cited lines didn't exist and were removed"
    case 'output_contained_secret':
      return 'A secret-like value was removed from the text'
    default:
      return warning
  }
}

export function agreementText(analysis: Pick<Analysis, 'agreement' | 'category' | 'rules_category'>): string | null {
  if (analysis.agreement === true) return 'AI and rules agree'
  if (analysis.agreement === false) {
    return `AI says ${categoryLabel(analysis.category)}, rules say ${categoryLabel(analysis.rules_category)} — check manually`
  }
  return null
}

export function sourceFooter(analysis: Pick<Analysis, 'source' | 'model' | 'prompt_version' | 'rule_id'>): string {
  return analysis.source === 'ai'
    ? `AI · ${analysis.model} · prompt ${analysis.prompt_version}`
    : `Rules · ${analysis.rule_id ?? 'unknown rule'}`
}

const FALLBACK_NOTES: Record<NonNullable<Analysis['fallback_reason']>, string> = {
  ai_disabled: 'AI analysis is turned off',
  ai_rejected: 'The AI answer failed checks',
  ai_pending: 'AI analysis in progress',
  ai_failed: 'AI analysis unavailable',
}

export function fallbackNote(reason: Analysis['fallback_reason']): string | null {
  return reason ? `${FALLBACK_NOTES[reason]} — showing the rules result.` : null
}

export function evidenceLabel(source: Analysis['excerpt_source']): string {
  return source === 'junit' ? 'From the JUnit failure text' : 'From the CI job log'
}
