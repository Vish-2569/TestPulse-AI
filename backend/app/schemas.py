from datetime import date, datetime
from enum import IntEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

RepoPart = Annotated[
    str, StringConstraints(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_.-]+$")
]


class RepoConnect(BaseModel):
    owner: RepoPart
    name: RepoPart


class RepoOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    github_id: int
    owner: str
    name: str
    default_branch: str
    connected_at: datetime


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    run_id: int
    github_job_id: int
    name: str
    status: str
    conclusion: str | None
    started_at: datetime | None
    completed_at: datetime | None
    failed_step: str | None


class RunTestOut(BaseModel):
    test_case_id: int
    classname: str
    name: str
    file: str | None
    variant: str
    status: Literal["passed", "failed", "error", "skipped"]
    duration_ms: int | None
    failure_type: str | None
    failure_message: str | None


class JobStatusOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    type: str
    payload: dict
    status: str
    attempts: int
    last_error: str | None
    created_at: datetime
    finished_at: datetime | None


class TestCaseOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    classname: str
    name: str
    file: str | None
    first_seen_at: datetime


class TestResultOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    run_id: int
    variant: str
    status: Literal["passed", "failed", "error", "skipped"]
    duration_ms: int | None
    failure_type: str | None
    failure_message: str | None


TestStatus = Literal["passed", "failed", "error", "skipped"]


class TestStatsOut(BaseModel):
    test_case_id: int
    classname: str
    name: str
    file: str | None
    total: int
    passed: int
    failed: int
    error: int
    skipped: int
    pass_rate: float | None
    median_duration_ms: int | None
    p90_duration_ms: int | None
    last_status: TestStatus | None
    last_run_at: datetime | None
    last_failed_at: datetime | None


class VariantStatsOut(BaseModel):
    variant: str
    total: int
    passed: int
    failed: int
    error: int
    skipped: int
    pass_rate: float | None


FlakyState = Literal["flaky", "failing", "stable", "insufficient_data"]


class FlakyScoreOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    test_case_id: int
    state: FlakyState
    is_flaky: bool
    score: float
    runs_considered: int
    failures: int
    flips: int
    flip_rate: float | None
    same_commit_flaky_count: int
    flaky_commits: list[str]
    reasons: list[str]
    computed_at: datetime


class FlakyTestItemOut(BaseModel):
    test_id: int
    # "classname::name", or just the name when there is no classname.
    name: str
    classname: str
    file: str | None
    state: FlakyState
    score: float
    runs: int
    failures: int
    failure_rate: float | None
    flips: int
    flip_rate: float | None
    # Newest failed or errored result on the default branch.
    last_failure_at: datetime | None
    failure_group_id: int | None
    scored_at: datetime


class FlakyTestPageOut(BaseModel):
    items: list[FlakyTestItemOut]
    total: int
    page: int
    page_size: int


class FlakySummaryOut(BaseModel):
    flaky: int
    failing: int
    stable: int
    insufficient_data: int
    absent_from_default_branch: int
    default_branch: str
    computed_at: datetime | None


class TestRepoOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    owner: str
    name: str
    default_branch: str


class EvidenceResultOut(BaseModel):
    variant: str
    status: TestStatus


class EvidenceRunOut(BaseModel):
    run_id: int
    run_number: int | None
    github_run_id: int
    html_url: str
    # True when any variant failed (the scorer's run-level outcome).
    failed: bool
    # One entry per variant, sorted by variant name.
    results: list[EvidenceResultOut]


class SameCommitOut(BaseModel):
    sha: str
    short_sha: str
    # Executed results on this commit (every variant of every run), as the scorer counts them.
    passed: int
    failed: int
    run_numbers: list[int | None]
    runs: list[EvidenceRunOut]


class FlakyThresholdsOut(BaseModel):
    min_runs: int
    min_flips: int
    min_flip_rate: float
    min_failures: int
    window_runs: int
    failing_streak: int


class FlakyEvidenceOut(BaseModel):
    """The scorer's inputs and verdict, recomputed now on the default branch's scoring window."""

    branch: str
    state: FlakyState
    score: float
    runs: int
    failures: int
    flips: int
    flip_rate: float | None
    same_commit: list[SameCommitOut]
    thresholds: FlakyThresholdsOut
    reasons: list[str]


class TestDetailOut(TestStatsOut):
    full_name: str
    repo: TestRepoOut
    # Distinct runs behind `total` results (one result per variant per run).
    run_count: int
    by_variant: list[VariantStatsOut]
    flaky: FlakyScoreOut | None = None
    failure_group_id: int | None
    evidence: FlakyEvidenceOut


class TestHistoryOut(BaseModel):
    run_id: int
    github_run_id: int
    run_number: int | None
    run_attempt: int
    html_url: str
    head_sha: str
    short_sha: str
    head_branch: str | None
    run_created_at: datetime
    started_at: datetime | None
    variant: str
    status: TestStatus
    duration_ms: int | None
    failure_type: str | None
    failure_message: str | None


GroupStatus = Literal["open", "resolved"]
AIStatus = Literal["verified", "weak", "rejected"]
AnalysisSource = Literal["ai", "rules"]
FallbackReason = Literal["ai_disabled", "ai_rejected", "ai_pending", "ai_failed"]


class EvidenceOut(BaseModel):
    line: int
    text: str


class AIAnalysisOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    source: AnalysisSource
    rule_id: str | None
    status: AIStatus
    excerpt_source: Literal["junit", "log"]
    category: str | None
    summary: str | None
    likely_cause: str | None
    next_step: str | None
    evidence: list[EvidenceOut]
    model: str
    prompt_version: str
    model_confidence: float | None
    warnings: list[str]
    input_tokens: int | None
    output_tokens: int | None
    latency_ms: int
    created_at: datetime
    # Set only when the rules result is returned instead of an AI answer.
    fallback_reason: FallbackReason | None = None
    rules_category: str | None = None
    # AI category == rules category; None without a usable AI answer or a rules result.
    agreement: bool | None = None


class FailureGroupOut(BaseModel):
    id: int
    kind: Literal["test", "job"]
    title: str
    test_case_id: int | None
    test_name: str | None
    status: GroupStatus
    occurrence_count: int
    first_seen_at: datetime | None
    last_seen_at: datetime | None
    last_run_id: int | None
    cluster_id: int | None
    reopened_count: int
    resolved_at: datetime | None
    branches: list[str]
    is_new: bool
    ai_status: AIStatus | None
    ai_category: str | None
    # From the preferred analysis: a usable current AI answer, else the rules result.
    category: str | None
    category_source: AnalysisSource | None
    # AI category == rules category; None without a usable AI answer and a rules result.
    agreement: bool | None


class AnalysisQueuedOut(BaseModel):
    job_id: int


class FailureGroupPageOut(BaseModel):
    items: list[FailureGroupOut]
    total: int
    page: int
    page_size: int


class FailureGroupSummaryOut(BaseModel):
    open: int
    resolved: int
    new_last_24h: int
    regressed: int
    clusters: int


class GroupFlakyOut(BaseModel):
    state: FlakyState
    score: float
    reasons: list[str]


class RelatedGroupOut(BaseModel):
    id: int
    title: str
    test_name: str | None
    occurrence_count: int


class FailureGroupDetailOut(FailureGroupOut):
    signature: str
    fingerprint: str
    # Distinct variants and branches over all occurrences.
    variant_count: int
    branch_count: int
    latest_excerpt: str | None
    flaky: GroupFlakyOut | None
    related_groups: list[RelatedGroupOut]


class FailureOccurrenceOut(BaseModel):
    failure_id: int
    run_id: int
    github_run_id: int
    # GitHub's "#22"; null for runs stored before it was recorded and not synced since.
    run_number: int | None
    workflow_name: str
    run_attempt: int
    head_branch: str | None
    head_sha: str
    short_sha: str
    # When the run that produced this occurrence was created.
    run_created_at: datetime
    variant: str | None
    job_name: str | None
    test_name: str | None
    source: Literal["junit", "log"]
    # The group's oldest occurrence.
    is_first: bool
    html_url: str
    excerpt: str


class FailureOccurrencePageOut(BaseModel):
    items: list[FailureOccurrenceOut]
    total: int
    page: int
    page_size: int


class FailureGroupStatusIn(BaseModel):
    status: GroupStatus


TriageLabel = Literal["regression", "new", "known_flaky", "seen_before"]


class RunFailureOut(BaseModel):
    failure_id: int
    group_id: int
    kind: Literal["test", "job"]
    title: str
    test_id: int | None
    test_name: str | None
    variant: str | None
    group_occurrence_count: int
    group_first_seen_at: datetime | None
    group_status: GroupStatus
    is_first_occurrence: bool
    category: str | None
    category_source: AnalysisSource | None
    # regression > new > known_flaky > seen_before; see failure_queries.failure_triage.
    triage: TriageLabel


class RunTestCountsOut(BaseModel):
    """Results summed over variants; failed includes errors."""

    passed: int
    failed: int
    skipped: int


class TriageCountsOut(BaseModel):
    """Distinct failure groups in the run per triage label."""

    new: int = 0
    regression: int = 0
    known_flaky: int = 0
    seen_before: int = 0


class RunItemOut(BaseModel):
    id: int
    github_run_id: int
    run_number: int | None
    run_attempt: int
    workflow_name: str
    branch: str | None
    event: str
    head_sha: str
    short_sha: str
    status: str
    conclusion: str | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    duration_seconds: int | None
    html_url: str
    # None when the run has no test results (e.g. it failed before the tests ran).
    tests: RunTestCountsOut | None
    triage: TriageCountsOut


class RunPageOut(BaseModel):
    items: list[RunItemOut]
    total: int
    page: int
    page_size: int


class BranchOut(BaseModel):
    name: str
    runs: int
    last_run_at: datetime
    is_default: bool


class RunJobOut(JobOut):
    duration_seconds: int | None
    html_url: str


class RunVariantOut(BaseModel):
    variant: str
    passed: int
    # Includes errors.
    failed: int
    skipped: int
    total: int
    # Sum of the variant's test durations.
    duration_ms: int | None


class RunVerdictOut(BaseModel):
    kind: Literal["passed", "all_known_flaky", "needs_attention", "no_test_data"]
    text: str
    failed_jobs: list[str]


class RunDetailOut(RunItemOut):
    jobs: list[RunJobOut]
    variants: list[RunVariantOut]
    failures: list[RunFailureOut]
    verdict: RunVerdictOut


class SummaryWindow(IntEnum):
    """Allowed overview windows, in days."""

    week = 7
    fortnight = 14
    month = 30


class TrendDayOut(BaseModel):
    date: date
    passed: int
    failed: int


class SummaryAIOut(BaseModel):
    # Groups whose preferred analysis is a usable AI answer (verified or weak).
    groups_with_analysis: int
    # Groups that have both a usable AI answer and a rules result.
    groups_compared: int
    agreement_rate: float | None


class SummaryFailureGroupOut(BaseModel):
    id: int
    title: str
    kind: Literal["test", "job"]
    occurrences: int
    last_seen: datetime | None
    category: str | None
    category_source: Literal["ai", "rules"] | None
    agreement: bool | None


class SummaryFlakyTestOut(BaseModel):
    test_case_id: int
    name: str
    score: float
    state: FlakyState
    runs: int
    failures: int


class SummaryRunOut(BaseModel):
    id: int
    github_run_id: int
    run_attempt: int
    workflow_name: str
    branch: str | None
    status: str
    conclusion: str | None
    created_at: datetime
    started_at: datetime | None
    duration_seconds: int | None
    html_url: str


class RepoSummaryOut(BaseModel):
    repo_id: int
    days: int
    default_branch: str
    window_start: datetime
    run_success_rate: float | None
    runs_succeeded: int
    runs_failed: int
    median_run_duration_seconds: float | None
    open_failure_groups: int
    new_failure_groups: int
    flaky_tests: int
    failing_tests: int
    ai: SummaryAIOut
    last_synced_at: datetime | None
    trend: list[TrendDayOut]
    top_failure_groups: list[SummaryFailureGroupOut]
    top_flaky_tests: list[SummaryFlakyTestOut]
    latest_runs: list[SummaryRunOut]


class HealthOut(BaseModel):
    status: Literal["ok"]
    version: str


class WorkerCheckOut(BaseModel):
    status: Literal["ok", "stale", "never_seen", "unknown"]
    last_seen_at: datetime | None
    age_seconds: float | None = None
    worker_id: str | None = None
    hostname: str | None = None
    pid: int | None = None
    stopped: bool | None = None


class QueueCheckOut(BaseModel):
    queued: int
    running: int
    failed: int
    oldest_queued_age_seconds: float | None


class ReadyChecksOut(BaseModel):
    database: Literal["ok", "unreachable"]
    schema_: Literal["ok", "outdated", "unknown"] = Field(alias="schema")
    worker: WorkerCheckOut
    queue: QueueCheckOut | None

    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)


class ReadyOut(BaseModel):
    # ready: this instance can serve requests (database and schema). status adds the worker:
    # ok, degraded (ready, but the worker is stale/stopped/never seen) or not_ready (503).
    ready: bool
    status: Literal["ok", "degraded", "not_ready"]
    checks: ReadyChecksOut


class AuthStateOut(BaseModel):
    authenticated: bool
    expires_at: datetime | None
    # False when ADMIN_PASSWORD_HASH is not set: the server is read-only.
    admin_enabled: bool
