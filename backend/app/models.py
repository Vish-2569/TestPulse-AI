from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


class Repository(Base):
    __tablename__ = "repositories"

    id: Mapped[int] = mapped_column(primary_key=True)
    github_id: Mapped[int] = mapped_column(BigInteger, unique=True, nullable=False)
    owner: Mapped[str] = mapped_column(nullable=False)
    name: Mapped[str] = mapped_column(nullable=False)
    default_branch: Mapped[str] = mapped_column(default="main", server_default="main")
    token_enc: Mapped[str | None] = mapped_column(Text)
    webhook_secret_enc: Mapped[str | None] = mapped_column(Text)
    connected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    runs: Mapped[list["WorkflowRun"]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True
    )
    test_cases: Mapped[list["TestCase"]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True
    )


class WorkflowRun(Base):
    __tablename__ = "workflow_runs"
    __table_args__ = (
        UniqueConstraint("github_run_id", "run_attempt", name="uq_workflow_runs_github_attempt"),
        Index("ix_workflow_runs_repo_created", "repo_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    repo_id: Mapped[int] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    github_run_id: Mapped[int] = mapped_column(BigInteger)
    # GitHub's per-workflow counter ("#22"); NULL until the next sync for runs stored earlier.
    run_number: Mapped[int | None]
    run_attempt: Mapped[int] = mapped_column(default=1, server_default="1")
    workflow_name: Mapped[str]
    head_sha: Mapped[str]
    head_branch: Mapped[str | None]
    event: Mapped[str]
    status: Mapped[str]
    conclusion: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_s: Mapped[int | None]
    github_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    tests_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failures_processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    jobs: Mapped[list["Job"]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True, order_by="Job.id"
    )
    test_results: Mapped[list["TestResult"]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True
    )


class RunArtifact(Base):
    __tablename__ = "run_artifacts"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'ingested', 'skipped', 'failed', 'expired')",
            name="ck_run_artifacts_status",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("workflow_runs.id", ondelete="CASCADE"))
    github_artifact_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    name: Mapped[str]
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[str]
    tests_ingested: Mapped[int] = mapped_column(default=0, server_default="0")
    error: Mapped[str | None] = mapped_column(Text)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TestCase(Base):
    __tablename__ = "test_cases"
    __table_args__ = (
        UniqueConstraint("repo_id", "classname", "name", name="uq_test_cases_repo_class_name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    repo_id: Mapped[int] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    classname: Mapped[str] = mapped_column(default="", server_default="")
    name: Mapped[str]
    file: Mapped[str | None]
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    results: Mapped[list["TestResult"]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True
    )


class TestResult(Base):
    __tablename__ = "test_results"
    __table_args__ = (
        UniqueConstraint(
            "test_case_id", "run_id", "variant", name="uq_test_results_case_run_variant"
        ),
        CheckConstraint(
            "status IN ('passed', 'failed', 'error', 'skipped')", name="ck_test_results_status"
        ),
        Index("ix_test_results_case_run", "test_case_id", "run_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    test_case_id: Mapped[int] = mapped_column(ForeignKey("test_cases.id", ondelete="CASCADE"))
    run_id: Mapped[int] = mapped_column(ForeignKey("workflow_runs.id", ondelete="CASCADE"))
    variant: Mapped[str]
    status: Mapped[str]
    duration_ms: Mapped[int | None]
    failure_type: Mapped[str | None]
    failure_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("workflow_runs.id", ondelete="CASCADE"))
    github_job_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    name: Mapped[str]
    status: Mapped[str]
    conclusion: Mapped[str | None]
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failed_step: Mapped[str | None]


class IngestJob(Base):
    __tablename__ = "ingest_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'done', 'failed')", name="ck_ingest_jobs_status"
        ),
        Index("ix_ingest_jobs_status_run_after", "status", "run_after"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    type: Mapped[str]
    payload: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    status: Mapped[str] = mapped_column(default="queued", server_default="queued")
    attempts: Mapped[int] = mapped_column(default=0, server_default="0")
    max_attempts: Mapped[int] = mapped_column(default=5, server_default="5")
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WorkerHeartbeat(Base):
    """One row per worker process; readiness reports the newest live one."""

    __tablename__ = "worker_heartbeats"
    __table_args__ = (Index("ix_worker_heartbeats_last_seen_at", "last_seen_at"),)

    worker_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    hostname: Mapped[str] = mapped_column(String(255))
    pid: Mapped[int]
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    stopped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WebhookDelivery(Base):
    __tablename__ = "webhook_deliveries"

    delivery_id: Mapped[str] = mapped_column(primary_key=True)
    event: Mapped[str]
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class FlakyScore(Base):
    """The current flakiness assessment for one test case."""

    __tablename__ = "flaky_scores"
    __table_args__ = (
        CheckConstraint(
            "state IN ('flaky', 'failing', 'stable', 'insufficient_data')",
            name="ck_flaky_scores_state",
        ),
        CheckConstraint("score >= 0 AND score <= 1", name="ck_flaky_scores_score_range"),
    )

    test_case_id: Mapped[int] = mapped_column(
        ForeignKey("test_cases.id", ondelete="CASCADE"), primary_key=True
    )
    state: Mapped[str]
    is_flaky: Mapped[bool]
    score: Mapped[float]
    runs_considered: Mapped[int] = mapped_column(default=0, server_default="0")
    failures: Mapped[int] = mapped_column(default=0, server_default="0")
    flips: Mapped[int] = mapped_column(default=0, server_default="0")
    flip_rate: Mapped[float | None]
    same_commit_flaky_count: Mapped[int] = mapped_column(default=0, server_default="0")
    flaky_commits: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    reasons: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    computed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class FailureGroup(Base):
    """Failures that share a fingerprint: the same kind, identity and normalised signature."""

    __tablename__ = "failure_groups"
    __table_args__ = (
        UniqueConstraint("repo_id", "fingerprint", name="uq_failure_groups_repo_fingerprint"),
        CheckConstraint("kind IN ('test', 'job')", name="ck_failure_groups_kind"),
        CheckConstraint("status IN ('open', 'resolved')", name="ck_failure_groups_status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    repo_id: Mapped[int] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    fingerprint: Mapped[str] = mapped_column(String(16))
    kind: Mapped[str]
    test_case_id: Mapped[int | None] = mapped_column(
        ForeignKey("test_cases.id", ondelete="SET NULL")
    )
    title: Mapped[str] = mapped_column(String(200))
    signature: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(default="open", server_default="open")
    occurrence_count: Mapped[int] = mapped_column(default=0, server_default="0")
    first_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("workflow_runs.id", ondelete="SET NULL")
    )
    # Smallest group id of the near-duplicate cluster this group belongs to, if any.
    cluster_id: Mapped[int | None]
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # How many times a resolved group reopened because the failure came back.
    reopened_count: Mapped[int] = mapped_column(default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Failure(Base):
    """One occurrence of a failure group. The excerpt is always redacted."""

    __tablename__ = "failures"
    __table_args__ = (
        UniqueConstraint("run_id", "source_key", name="uq_failures_run_source_key"),
        CheckConstraint("source IN ('junit', 'log')", name="ck_failures_source"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("failure_groups.id", ondelete="CASCADE"))
    run_id: Mapped[int] = mapped_column(ForeignKey("workflow_runs.id", ondelete="CASCADE"))
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"))
    test_result_id: Mapped[int | None] = mapped_column(
        ForeignKey("test_results.id", ondelete="CASCADE")
    )
    source: Mapped[str]
    source_key: Mapped[str]
    variant: Mapped[str | None]
    excerpt: Mapped[str] = mapped_column(Text)
    # True when this occurrence reopened its resolved group (the run is a regression for it).
    reopened_group: Mapped[bool] = mapped_column(default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AIAnalysis(Base):
    """One outcome per group, source, model and version.

    source="ai": a validated model answer (including rejections) per model and prompt version.
    source="rules": the deterministic categoriser, model="rules", prompt_version=RULES_VERSION.
    """

    __tablename__ = "ai_analyses"
    __table_args__ = (
        UniqueConstraint(
            "failure_group_id", "source", "model", "prompt_version", name="uq_ai_analyses_cache"
        ),
        CheckConstraint("source IN ('ai', 'rules')", name="ck_ai_analyses_source"),
        CheckConstraint(
            "(source = 'rules') = (rule_id IS NOT NULL)", name="ck_ai_analyses_rule_id"
        ),
        CheckConstraint("excerpt_source IN ('junit', 'log')", name="ck_ai_analyses_excerpt_source"),
        CheckConstraint("status IN ('verified', 'weak', 'rejected')", name="ck_ai_analyses_status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    failure_group_id: Mapped[int] = mapped_column(
        ForeignKey("failure_groups.id", ondelete="CASCADE")
    )
    failure_id: Mapped[int | None] = mapped_column(ForeignKey("failures.id", ondelete="SET NULL"))
    source: Mapped[str] = mapped_column(server_default="ai")
    rule_id: Mapped[str | None]
    excerpt_source: Mapped[str]
    status: Mapped[str]
    category: Mapped[str | None]
    summary: Mapped[str | None] = mapped_column(Text)
    likely_cause: Mapped[str | None] = mapped_column(Text)
    next_step: Mapped[str | None] = mapped_column(Text)
    evidence_lines: Mapped[list[int]] = mapped_column(ARRAY(Integer), server_default="{}")
    evidence_text: Mapped[dict[str, str]] = mapped_column(JSONB, server_default="{}")
    model_confidence: Mapped[float | None]
    warnings: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    errors: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    attempts: Mapped[int]
    model: Mapped[str]
    prompt_version: Mapped[str]
    prompt_hash: Mapped[str] = mapped_column(String(64))
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]
    latency_ms: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    @property
    def evidence(self) -> list[dict]:
        return [{"line": n, "text": self.evidence_text[str(n)]} for n in self.evidence_lines]
