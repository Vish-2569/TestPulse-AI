import { describe, expect, test } from 'vitest'
import {
  agreementText,
  CATEGORIES,
  categoryLabel,
  evidenceLabel,
  fallbackNote,
  sourceFooter,
  translateWarning,
  trustLabel,
} from './analysisText'

describe('analysis wording', () => {
  test('trust line', () => {
    expect(trustLabel('verified')).toBe('Evidence checked')
    expect(trustLabel('weak')).toBe('Check before acting')
  })

  test.each([
    ['ungrounded_reference:shop/payments.py', 'Mentions shop/payments.py, which is not in the evidence'],
    ['ungrounded_reference:C:\\work\\a.py:12', 'Mentions C:\\work\\a.py:12, which is not in the evidence'],
    ['evidence_weak', 'The cited lines are not error lines'],
    ['category_mismatch:timeout', "The category doesn't match the error text"],
    ['evidence_partly_invalid:3,999', "Some cited lines didn't exist and were removed"],
    ['output_contained_secret', 'A secret-like value was removed from the text'],
    ['something_new', 'something_new'],
  ])('warning %s', (warning, expected) => {
    expect(translateWarning(warning)).toBe(expected)
  })

  test('agreement and disagreement', () => {
    expect(agreementText({ agreement: true, category: 'timeout', rules_category: 'timeout' })).toBe('AI and rules agree')
    expect(agreementText({ agreement: false, category: 'suspected_flaky', rules_category: 'timeout' })).toBe(
      'AI says Suspected flaky, rules say Timeout — check manually',
    )
    expect(agreementText({ agreement: null, category: 'timeout', rules_category: 'timeout' })).toBeNull()
  })

  test('source footer', () => {
    expect(sourceFooter({ source: 'ai', model: 'gemini-x', prompt_version: 'v2', rule_id: null })).toBe(
      'AI · gemini-x · prompt v2',
    )
    expect(sourceFooter({ source: 'rules', model: 'rules', prompt_version: 'r1', rule_id: 'timeout' })).toBe(
      'Rules · timeout',
    )
  })

  test('fallback notes', () => {
    expect(fallbackNote('ai_disabled')).toBe('AI analysis is turned off — showing the rules result.')
    expect(fallbackNote('ai_rejected')).toBe('The AI answer failed checks — showing the rules result.')
    expect(fallbackNote('ai_pending')).toBe('AI analysis in progress — showing the rules result.')
    expect(fallbackNote('ai_failed')).toBe('AI analysis unavailable — showing the rules result.')
    expect(fallbackNote(null)).toBeNull()
  })

  test('evidence source and categories', () => {
    expect(evidenceLabel('junit')).toBe('From the JUnit failure text')
    expect(evidenceLabel('log')).toBe('From the CI job log')
    expect(CATEGORIES).toHaveLength(8)
    expect(categoryLabel('build_or_compile')).toBe('Build or compile')
    expect(categoryLabel(null)).toBe('Not categorised')
  })
})
