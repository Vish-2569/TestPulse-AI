"""Run failure-group analysis and maintain its versioned PostgreSQL cache."""

import hashlib
import logging
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.ai import prompt
from app.ai.analyze import AnalysisOutcome, analyze_failure
from app.ai.client import AIConfigError, FakeAIClient, GeminiClient, get_ai_client
from app.ai.prompt import BuiltPrompt, ExcerptLine, FailureContext
from app.config import get_settings
from app.models import (
    AIAnalysis,
    Failure,
    FailureGroup,
    FlakyScore,
    Job,
    Repository,
    TestCase,
    WorkflowRun,
)

logger = logging.getLogger(__name__)
AIClientFactory = Callable[[], GeminiClient | FakeAIClient | None]
_NUMBERED = re.compile(r"^ *(\d+) \| (.*)$")


class AIBudgetReached(Exception):
    def __init__(self, reset_at: datetime):
        self.reset_at = reset_at
        super().__init__(f"AI daily budget reached until {reset_at.isoformat()}")


def current_key():
    return and_(
        AIAnalysis.source == "ai",
        AIAnalysis.model == (get_settings().GEMINI_MODEL or "").strip(),
        AIAnalysis.prompt_version == prompt.PROMPT_VERSION,
    )


def preferred_order():
    return current_key().desc(), AIAnalysis.updated_at.desc(), AIAnalysis.id.desc()


def preferred_analysis(db: Session, group_id: int) -> AIAnalysis | None:
    return db.scalar(
        select(AIAnalysis)
        .where(AIAnalysis.failure_group_id == group_id)
        .order_by(*preferred_order())
        .limit(1)
    )


def analysis_badges():
    """One preferred badge per group for both SQL lists and the CLI."""
    return (
        select(
            AIAnalysis.failure_group_id,
            AIAnalysis.status.label("ai_status"),
            AIAnalysis.category.label("ai_category"),
        )
        .distinct(AIAnalysis.failure_group_id)
        .order_by(AIAnalysis.failure_group_id, *preferred_order())
        .subquery()
    )


def _excerpt(text: str) -> list[ExcerptLine]:
    lines = text.split("\n")
    if lines and _NUMBERED.fullmatch(lines[0]):
        # Only rendered entries, never the synthetic omission markers, can be cited.
        return [
            ExcerptLine(int(match[1]), match[2])
            for line in lines
            if (match := _NUMBERED.fullmatch(line))
        ]
    # Historical JUnit messages predate explicit numbering.
    return [ExcerptLine(i, line) for i, line in enumerate(lines, 1)]


def build_context(db: Session, group: FailureGroup, failure: Failure) -> FailureContext:
    repo = db.get(Repository, group.repo_id)
    run = db.get(WorkflowRun, failure.run_id)
    job = db.get(Job, failure.job_id) if failure.job_id else None
    test = db.get(TestCase, group.test_case_id) if group.test_case_id else None
    score = db.get(FlakyScore, test.id) if test else None
    test_name = None
    if test:
        test_name = f"{test.classname}::{test.name}" if test.classname else test.name
    lines = _excerpt(failure.excerpt)
    message = next((line.text.strip() for line in lines if line.text.strip()), None)
    return FailureContext(
        repo=f"{repo.owner}/{repo.name}",
        workflow=run.workflow_name,
        job=job.name if job else None,
        branch=run.head_branch,
        test_name=test_name,
        variant=failure.variant,
        failure_kind=group.kind,
        error_message=message if failure.source == "junit" else group.title,
        signature=group.signature,
        occurrence_count=group.occurrence_count,
        flaky_state=score.state if score else None,
        flaky_score=score.score if score else None,
        excerpt_source=failure.source,
        excerpt=lines,
    )


def _today(start: datetime):
    return or_(AIAnalysis.created_at >= start, AIAnalysis.updated_at >= start)


def _store(
    db: Session,
    failure: Failure,
    built: BuiltPrompt,
    outcome: AnalysisOutcome,
    model: str,
    force: bool,
    start: datetime,
) -> None:
    answer = outcome.analysis
    validation = outcome.validation
    values = {
        "failure_id": failure.id,
        "excerpt_source": failure.source,
        "status": outcome.status,
        "category": answer.category if answer else None,
        "summary": answer.summary if answer else None,
        "likely_cause": answer.likely_cause if answer else None,
        "next_step": answer.next_step if answer else None,
        "evidence_lines": validation.evidence_lines if validation and answer else [],
        "evidence_text": validation.evidence_text if validation and answer else {},
        "model_confidence": answer.confidence if answer else None,
        "warnings": validation.warnings if validation else [],
        "errors": outcome.attempt_errors,
        "attempts": outcome.attempts,
        "prompt_hash": hashlib.sha256((built.system + built.user).encode()).hexdigest(),
        "input_tokens": outcome.input_tokens,
        "output_tokens": outcome.output_tokens,
        "latency_ms": outcome.latency_ms,
        "updated_at": func.clock_timestamp(),
    }
    stmt = insert(AIAnalysis).values(
        failure_group_id=failure.group_id,
        source="ai",
        model=model,
        prompt_version=built.version,
        **values,
    )
    if force:
        # Replacing a cached answer must not erase today's earlier spend.
        values["attempts"] = case((_today(start), AIAnalysis.attempts), else_=0) + outcome.attempts
        stmt = stmt.on_conflict_do_update(constraint="uq_ai_analyses_cache", set_=values)
    else:
        stmt = stmt.on_conflict_do_nothing(constraint="uq_ai_analyses_cache")
    db.execute(stmt)


def analyze_group(
    db: Session, payload: dict, ai_client_factory: AIClientFactory | None = None
) -> None:
    settings = get_settings()
    group_id = payload["group_id"]
    force = payload.get("force", False)
    if not settings.AI_ENABLED:
        logger.info("AI disabled; skipping group %s", group_id)
        return
    group = db.get(FailureGroup, group_id)
    failure = db.scalar(
        select(Failure)
        .join(WorkflowRun, WorkflowRun.id == Failure.run_id)
        .where(Failure.group_id == group_id, Failure.excerpt.op("~")(r"\S"))
        .order_by(WorkflowRun.created_at.desc(), Failure.id.desc())
        .limit(1)
    )
    if group is None or failure is None:
        logger.info("Group %s missing or has no excerpt; skipping analysis", group_id)
        return

    # Serialize AI spending across workers, without locking unrelated queue or group rows.
    db.execute(select(func.pg_advisory_xact_lock(func.hashtext("testpulse.ai.daily_budget"))))
    if (
        not force
        and db.scalar(
            select(AIAnalysis.id).where(AIAnalysis.failure_group_id == group_id, current_key())
        )
        is not None
    ):
        logger.info("AI cache hit for group %s", group_id)
        db.commit()
        return
    start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    used = db.scalar(select(func.sum(AIAnalysis.attempts)).where(_today(start))) or 0
    available = settings.AI_MAX_CALLS_PER_DAY - used
    if available <= 0:
        raise AIBudgetReached(start + timedelta(days=1))
    model = (settings.GEMINI_MODEL or "").strip()
    client = (ai_client_factory or get_ai_client)()
    if client is None or not model:
        raise AIConfigError("AI client or model not configured")
    context = build_context(db, group, failure)
    built = prompt.build_prompt(context)
    outcome = analyze_failure(client, built, context, allow_correction=available > 1)
    _store(db, failure, built, outcome, model, force, start)
    db.commit()
    logger.info("AI group_id=%s status=%s attempts=%s", group_id, outcome.status, outcome.attempts)
