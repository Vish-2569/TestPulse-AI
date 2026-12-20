"""Run failure-group analysis and maintain its versioned PostgreSQL cache."""

import hashlib
import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from sqlalchemy import Select, Subquery, and_, case, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.ai import prompt, rules
from app.ai.analyze import AnalysisOutcome, analyze_failure
from app.ai.client import AIConfigError, FakeAIClient, GeminiClient, get_ai_client
from app.ai.prompt import BuiltPrompt, ExcerptLine, FailureContext
from app.config import get_settings
from app.models import (
    AIAnalysis,
    Failure,
    FailureGroup,
    FlakyScore,
    IngestJob,
    Job,
    Repository,
    TestCase,
    WorkflowRun,
)

logger = logging.getLogger(__name__)
AIClientFactory = Callable[[], GeminiClient | FakeAIClient | None]
_NUMBERED = re.compile(r"^ *(\d+) \| (.*)$")


class AIBudgetReached(Exception):
    """reset_at is the next UTC midnight on the database clock."""

    def __init__(self, reset_at: datetime):
        self.reset_at = reset_at
        super().__init__(f"AI daily budget reached until {reset_at.isoformat()}")


USABLE_AI = ("verified", "weak")
FallbackReason = Literal["ai_disabled", "ai_rejected", "ai_pending", "ai_failed"]


def current_key():
    return and_(
        AIAnalysis.source == "ai",
        AIAnalysis.model == (get_settings().GEMINI_MODEL or "").strip(),
        AIAnalysis.prompt_version == prompt.PROMPT_VERSION,
    )


def rules_key():
    return and_(
        AIAnalysis.source == "rules",
        AIAnalysis.model == rules.RULES_MODEL,
        AIAnalysis.prompt_version == rules.RULES_VERSION,
    )


def preferred_order():
    return current_key().desc(), AIAnalysis.updated_at.desc(), AIAnalysis.id.desc()


@dataclass
class PreferredAnalysis:
    row: AIAnalysis
    fallback_reason: FallbackReason | None
    rules_category: str | None
    agreement: bool | None


def _fallback_reason(db: Session, group_id: int, ai: AIAnalysis | None) -> FallbackReason:
    if not get_settings().AI_ENABLED:
        return "ai_disabled"
    if ai is not None:
        return "ai_rejected"
    latest_job = db.scalar(
        select(IngestJob.status)
        .where(
            IngestJob.type == "analyze_group",
            IngestJob.payload.contains({"group_id": group_id}),
        )
        .order_by(IngestJob.id.desc())
        .limit(1)
    )
    return "ai_failed" if latest_job == "failed" else "ai_pending"


def preferred_analysis(db: Session, group_id: int) -> PreferredAnalysis | None:
    """The current AI answer when usable, otherwise the current rules result."""
    rows = db.scalars(
        select(AIAnalysis).where(
            AIAnalysis.failure_group_id == group_id, or_(current_key(), rules_key())
        )
    ).all()
    ai = next((row for row in rows if row.source == "ai"), None)
    rules_row = next((row for row in rows if row.source == "rules"), None)
    rules_category = rules_row.category if rules_row else None
    if ai is not None and ai.status in USABLE_AI:
        agreement = ai.category == rules_category if rules_row else None
        return PreferredAnalysis(ai, None, rules_category, agreement)
    if rules_row is None:
        return None
    return PreferredAnalysis(rules_row, _fallback_reason(db, group_id, ai), rules_category, None)


@dataclass(frozen=True)
class AnalysisBadges:
    """Per-group badge columns for SQL lists and the CLI, joined without per-group queries."""

    ai: Subquery
    rules: Subquery

    def join(self, query: Select, group_id) -> Select:
        return query.outerjoin(self.ai, self.ai.c.failure_group_id == group_id).outerjoin(
            self.rules, self.rules.c.failure_group_id == group_id
        )

    def columns(self) -> list:
        ai, rules_row = self.ai.c, self.rules.c
        usable = and_(ai.is_current, ai.status.in_(USABLE_AI))
        has_rules = rules_row.failure_group_id.is_not(None)
        return [
            ai.status.label("ai_status"),
            ai.category.label("ai_category"),
            case((usable, ai.category), else_=rules_row.category).label("category"),
            case((usable, "ai"), (has_rules, "rules"), else_=None).label("category_source"),
            rules_row.category.label("rules_category"),
            case((and_(usable, has_rules), ai.category == rules_row.category), else_=None).label(
                "agreement"
            ),
        ]


def analysis_badges() -> AnalysisBadges:
    # The AI badge keeps showing the newest AI row, current or not, as before.
    ai = (
        select(
            AIAnalysis.failure_group_id,
            AIAnalysis.status,
            AIAnalysis.category,
            current_key().label("is_current"),
        )
        .where(AIAnalysis.source == "ai")
        .distinct(AIAnalysis.failure_group_id)
        .order_by(AIAnalysis.failure_group_id, *preferred_order())
        .subquery("ai_badge")
    )
    # The unique cache key allows at most one current rules row per group.
    rules_badge = (
        select(AIAnalysis.failure_group_id, AIAnalysis.category)
        .where(rules_key())
        .subquery("rules_badge")
    )
    return AnalysisBadges(ai, rules_badge)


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


def _budget_day_start(db: Session) -> datetime:
    """Start of the current UTC day on the database clock, the clock that writes the rows."""
    utc_now = func.timezone("UTC", func.now())
    return db.scalar(select(func.timezone("UTC", func.date_trunc("day", utc_now))))


def _today(start: datetime):
    # Rules rows never spend AI calls; keep them out of the budget explicitly.
    return and_(
        AIAnalysis.source == "ai",
        or_(AIAnalysis.created_at >= start, AIAnalysis.updated_at >= start),
    )


def _store_rules(db: Session, group: FailureGroup, failure: Failure) -> None:
    """Categorise once per group and RULES_VERSION; commit so AI errors cannot undo it."""
    cached = db.scalar(
        select(AIAnalysis.id).where(AIAnalysis.failure_group_id == group.id, rules_key())
    )
    if cached is not None:
        return
    context = build_context(db, group, failure)
    started = time.perf_counter()
    result = rules.categorise(context)
    latency_ms = round((time.perf_counter() - started) * 1000)
    inputs = json.dumps(
        [
            rules.RULES_VERSION,
            context.error_message,
            context.flaky_state,
            [[line.number, line.text] for line in context.excerpt],
        ]
    )
    db.execute(
        insert(AIAnalysis)
        .values(
            failure_group_id=group.id,
            failure_id=failure.id,
            source="rules",
            rule_id=result.rule_id,
            excerpt_source=failure.source,
            status=result.status,
            category=result.category,
            summary=result.summary,
            likely_cause=f"Matched rule {result.rule_id}",
            next_step=result.next_step,
            evidence_lines=result.evidence_lines,
            evidence_text=result.evidence_text,
            model_confidence=None,
            warnings=[],
            errors=[],
            attempts=0,
            model=rules.RULES_MODEL,
            prompt_version=rules.RULES_VERSION,
            prompt_hash=hashlib.sha256(inputs.encode()).hexdigest(),
            input_tokens=None,
            output_tokens=None,
            latency_ms=latency_ms,
        )
        .on_conflict_do_nothing(constraint="uq_ai_analyses_cache")
    )
    db.commit()
    logger.info("Rules group_id=%s rule=%s status=%s", group.id, result.rule_id, result.status)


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


def _latest_failure(db: Session, group_id: int, *, with_excerpt: bool) -> Failure | None:
    query = (
        select(Failure)
        .join(WorkflowRun, WorkflowRun.id == Failure.run_id)
        .where(Failure.group_id == group_id)
    )
    if with_excerpt:
        query = query.where(Failure.excerpt.op("~")(r"\S"))
    return db.scalar(query.order_by(WorkflowRun.created_at.desc(), Failure.id.desc()).limit(1))


def analyze_group(
    db: Session, payload: dict, ai_client_factory: AIClientFactory | None = None
) -> None:
    settings = get_settings()
    group_id = payload["group_id"]
    force = payload.get("force", False)
    group = db.get(FailureGroup, group_id)
    failure = _latest_failure(db, group_id, with_excerpt=True) if group else None
    # Rules first and always, even for an empty excerpt (it becomes a weak "unknown").
    target = failure or (_latest_failure(db, group_id, with_excerpt=False) if group else None)
    if group is not None and target is not None:
        _store_rules(db, group, target)
    if not settings.AI_ENABLED:
        logger.info("AI disabled; group %s categorised by rules only", group_id)
        return
    if group is None or failure is None:
        logger.info("Group %s missing or has no excerpt; skipping AI analysis", group_id)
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
    start = _budget_day_start(db)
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
