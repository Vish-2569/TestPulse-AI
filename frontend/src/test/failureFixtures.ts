import { http, HttpResponse } from 'msw/http'
import type { Analysis, FailureGroup, FailureGroupDetail, Occurrence, OccurrencePage } from '../api/client'

const HOUR = 3_600_000
const ago = (hours: number) => new Date(Date.now() - hours * HOUR).toISOString()

export function makeGroup(id: number, overrides: Partial<FailureGroup> = {}): FailureGroup {
  return {
    id,
    kind: 'test',
    title: `Failure ${id}`,
    test_case_id: id + 100,
    test_name: `tests.test_shop::test_${id}`,
    status: 'open',
    occurrence_count: 1,
    first_seen_at: ago(48),
    last_seen_at: ago(2),
    last_run_id: 1,
    cluster_id: null,
    reopened_count: 0,
    resolved_at: null,
    branches: ['main'],
    is_new: false,
    ai_status: null,
    ai_category: null,
    category: 'unknown',
    category_source: 'rules',
    agreement: null,
    ...overrides,
  }
}

/** 25 groups: three distinctive ones first, then plain open groups, then two resolved ones. */
export function failureGroups(): FailureGroup[] {
  return [
    makeGroup(11, {
      title: 'Failed: Timeout (>2.0s) from pytest-timeout.',
      occurrence_count: 4,
      category: 'timeout',
      category_source: 'ai',
      ai_status: 'verified',
      ai_category: 'timeout',
      agreement: true,
      cluster_id: 11,
      branches: ['main', 'feature/x'],
    }),
    makeGroup(12, {
      title: 'assert 4.5 == 6',
      occurrence_count: 2,
      category: 'suspected_flaky',
      category_source: 'ai',
      ai_status: 'weak',
      ai_category: 'suspected_flaky',
      agreement: false,
      reopened_count: 1,
      cluster_id: 11,
    }),
    makeGroup(13, {
      kind: 'job',
      title: "ModuleNotFoundError: No module named 'babel'",
      test_case_id: null,
      test_name: null,
      category: 'dependency',
    }),
    ...Array.from({ length: 20 }, (_, index) => makeGroup(14 + index)),
    makeGroup(40, { status: 'resolved', resolved_at: ago(1), title: 'Resolved failure' }),
    makeGroup(41, { status: 'resolved', resolved_at: ago(3), title: 'Another resolved failure' }),
  ]
}

export function detailOf(group: FailureGroup, groups: FailureGroup[] = failureGroups()): FailureGroupDetail {
  const related = group.cluster_id
    ? groups.filter((other) => other.cluster_id === group.cluster_id && other.id !== group.id)
    : []
  return {
    ...group,
    signature: `${group.title}\ntests/test_shop.py:<N>: Failed`,
    fingerprint: '0123456789abcdef',
    variant_count: 2,
    branch_count: group.branches.length,
    latest_excerpt: group.title,
    flaky: null,
    related_groups: related.map((other) => ({
      id: other.id,
      title: other.title,
      test_name: other.test_name,
      occurrence_count: other.occurrence_count,
    })),
  }
}

export function makeAnalysis(overrides: Partial<Analysis> = {}): Analysis {
  return {
    source: 'ai',
    rule_id: null,
    status: 'verified',
    excerpt_source: 'junit',
    category: 'timeout',
    summary: 'The inventory API test exceeded its 2 s limit.',
    likely_cause: 'time.sleep(5) inside a test limited to 2 seconds',
    next_step: 'Remove the sleep or raise the timeout for this test',
    evidence: [
      { line: 1, text: 'Failed: Timeout (>2.0s) from pytest-timeout.' },
      { line: 5, text: '>       time.sleep(5)' },
    ],
    model: 'gemini-test',
    prompt_version: 'v2',
    model_confidence: 0.9,
    warnings: [],
    input_tokens: 812,
    output_tokens: 96,
    latency_ms: 1200,
    created_at: ago(1),
    fallback_reason: null,
    rules_category: 'timeout',
    agreement: true,
    ...overrides,
  }
}

export function rulesAnalysis(overrides: Partial<Analysis> = {}): Analysis {
  return makeAnalysis({
    source: 'rules',
    rule_id: 'timeout',
    model: 'rules',
    prompt_version: 'r1',
    model_confidence: null,
    input_tokens: null,
    output_tokens: null,
    latency_ms: 0,
    agreement: null,
    summary: 'tests.test_shop::test_11 exceeded a time limit: Failed: Timeout (>2.0s) from pytest-timeout.',
    likely_cause: 'Matched rule timeout',
    ...overrides,
  })
}

export function occurrencesOf(groupId: number, total = 3): Occurrence[] {
  return Array.from({ length: total }, (_, index) => {
    const githubRunId = 50_000_000 + groupId * 100 + index
    return {
      failure_id: groupId * 100 + index,
      run_id: groupId * 10 + index,
      github_run_id: githubRunId,
      // The oldest run was stored before run numbers were recorded.
      run_number: index === total - 1 ? null : 40 - index,
      workflow_name: 'CI',
      run_attempt: index === 0 ? 2 : 1,
      head_branch: index % 2 ? 'feature/x' : 'main',
      head_sha: `${'abcdef1234567'.slice(index)}${'0'.repeat(27 + index)}`,
      short_sha: 'abcdef1234567'.slice(index, index + 7),
      run_created_at: ago(index * 5 + 1),
      variant: 'test-results-py3.12',
      job_name: null,
      test_name: `tests.test_shop::test_${groupId}`,
      source: 'junit',
      is_first: index === total - 1,
      html_url: `https://github.com/acme/shop/actions/runs/${githubRunId}${index === 0 ? '/attempts/2' : ''}`,
      excerpt: 'Failed',
    }
  })
}

const ANALYSES: Record<number, Analysis> = {
  11: makeAnalysis(),
  12: makeAnalysis({
    status: 'weak',
    category: 'suspected_flaky',
    rules_category: 'timeout',
    agreement: false,
    warnings: ['ungrounded_reference:shop/inventory.py', 'evidence_weak'],
  }),
  13: rulesAnalysis({ category: 'dependency', rule_id: 'dependency', fallback_reason: 'ai_disabled', excerpt_source: 'log' }),
}

/** Read-only defaults; tests that change data install their own stateful handlers. */
export const failureHandlers = [
  http.get('/api/repos/:repoId/failure-groups', ({ request }) => {
    const params = new URL(request.url).searchParams
    const status = params.get('status') ?? 'open'
    const category = params.get('category')
    const q = params.get('q')?.toLowerCase()
    const page = Number(params.get('page') ?? 1)
    const pageSize = Number(params.get('page_size') ?? 20)
    const matching = failureGroups().filter(
      (group) =>
        (status === 'all' || group.status === status) &&
        (!category || group.category === category) &&
        (!q || group.title.toLowerCase().includes(q) || (group.test_name ?? '').toLowerCase().includes(q)),
    )
    return HttpResponse.json({
      items: matching.slice((page - 1) * pageSize, page * pageSize),
      total: matching.length,
      page,
      page_size: pageSize,
    })
  }),
  http.get('/api/failure-groups/:groupId', ({ params }) => {
    const group = failureGroups().find((item) => item.id === Number(params.groupId))
    return group
      ? HttpResponse.json(detailOf(group))
      : HttpResponse.json({ detail: 'Failure group not found' }, { status: 404 })
  }),
  http.get('/api/failure-groups/:groupId/analysis', ({ params }) => {
    const analysis = ANALYSES[Number(params.groupId)]
    return analysis
      ? HttpResponse.json(analysis)
      : HttpResponse.json({ detail: 'No analysis for this failure group' }, { status: 404 })
  }),
  http.get('/api/failure-groups/:groupId/occurrences', ({ params, request }) => {
    const search = new URL(request.url).searchParams
    const page = Number(search.get('page') ?? 1)
    const pageSize = Number(search.get('page_size') ?? 20)
    const all = occurrencesOf(Number(params.groupId))
    const body: OccurrencePage = {
      items: all.slice((page - 1) * pageSize, page * pageSize),
      total: all.length,
      page,
      page_size: pageSize,
    }
    return HttpResponse.json(body)
  }),
]
