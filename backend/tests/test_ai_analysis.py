"""PostgreSQL integration checks for queued analysis. No live AI or GitHub requests."""

import hashlib
import logging
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app import worker
from app.ai import prompt
from app.ai.client import AIConfigError, AIResult, AIUnavailable, FakeAIClient
from app.ai.schema import AnalysisOut
from app.config import get_settings
from app.models import AIAnalysis, FlakyScore, IngestJob
from app.queue import enqueue_analysis
from app.services import ai_analysis
from scripts import analyze_groups, show_groups
from tests.test_failure_grouping import FLAKY_LOG, PY312, Scenario

MESSAGE = "Timeout: inventory sync timed out"
MODEL = "offline-model"


@pytest.fixture
def settings(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "AI_ENABLED", True)
    monkeypatch.setattr(settings, "GEMINI_MODEL", MODEL)
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "offline-" + "private-marker")
    monkeypatch.setattr(settings, "AI_MAX_CALLS_PER_DAY", 50)
    monkeypatch.setattr(settings, "AI_MAX_PROMPT_CHARS", 12000)
    return settings


@pytest.fixture
def scenario(clean_db, fake_github, settings):
    with Session(clean_db) as db:
        yield Scenario(db, fake_github)


def fail(scenario, name="test_inventory", message=MESSAGE):
    run = scenario.run()
    scenario.result(run, name, "failed", message)
    scenario.process(run)
    return scenario.groups()[-1]


def jobs(db):
    return db.scalars(
        select(IngestJob).where(IngestJob.type == "analyze_group").order_by(IngestJob.id)
    ).all()


def analyses(db):
    return db.scalars(select(AIAnalysis).order_by(AIAnalysis.id)).all()


def answer(line=1, summary="Inventory sync timed out"):
    return AnalysisOut(
        category="timeout",
        summary=summary,
        likely_cause="Inventory deadline exceeded",
        next_step="Check inventory response time",
        evidence_lines=[line],
        confidence=0.85,
    )


def process(scenario, fake):
    db = scenario.db
    assert worker.run_once(sessionmaker(db.get_bind()), lambda: scenario.gh, lambda: fake)
    db.expire_all()
    return jobs(db)[-1]


def refresh(scenario, group, *, force=False):
    job, created = enqueue_analysis(scenario.db, group.id, force=force)
    assert created
    scenario.db.commit()
    return job


def test_only_new_groups_enqueue_and_regression_does_not(scenario):
    group = fail(scenario)
    db = scenario.db
    (job,) = jobs(db)
    assert job.payload == {"group_id": group.id, "force": False}
    process(scenario, FakeAIClient(analysis=answer()))
    group.status = "resolved"
    group.resolved_at = group.first_seen_at + timedelta(minutes=1)
    db.commit()
    fail(scenario)
    assert group.status == "open" and group.reopened_count == 1
    assert len(jobs(db)) == 1 and job.status == "done"


def test_disabled_grouping_queues_nothing(scenario, settings):
    settings.AI_ENABLED = False
    fail(scenario)
    assert not jobs(scenario.db)


def test_verified_outcome_and_cache(scenario):
    group = fail(scenario, message=MESSAGE + "\nstack trace")
    failure = scenario.failures()[0]
    assert failure.excerpt == f"    1 | {MESSAGE}\n    2 | stack trace"
    response = answer()
    fake = FakeAIClient(
        responses=[AIResult(response, response.model_dump_json(), MODEL, 100, 32, 765)]
    )
    assert process(scenario, fake).status == "done"
    (row,) = analyses(scenario.db)
    sent = fake.last_prompt
    assert row.excerpt_source == "junit"
    assert "excerpt_source: junit failure text\n" in sent.user
    assert f"L1: {MESSAGE}" in sent.user
    assert (row.failure_group_id, row.failure_id, row.source) == (group.id, failure.id, "ai")
    assert row.status == "verified" and row.category == response.category
    assert (row.summary, row.likely_cause, row.next_step) == (
        response.summary,
        response.likely_cause,
        response.next_step,
    )
    assert row.evidence_lines == [1] and row.evidence_text == {"1": MESSAGE}
    assert row.model_confidence == response.confidence and row.attempts == 1
    assert row.errors == row.warnings == []
    assert (row.model, row.prompt_version) == (MODEL, prompt.PROMPT_VERSION)
    assert row.prompt_hash == hashlib.sha256((sent.system + sent.user).encode()).hexdigest()
    assert (row.input_tokens, row.output_tokens, row.latency_ms) == (100, 32, 765)
    assert row.created_at and row.updated_at
    refresh(scenario, group)
    unused = FakeAIClient(analysis=answer())
    assert process(scenario, unused).status == "done" and unused.calls == 0


def test_model_and_prompt_version_invalidate_cache_and_api_prefers_current(
    scenario, settings, monkeypatch, client
):
    group = fail(scenario)
    endpoint = f"/api/failure-groups/{group.id}/analysis"
    fake = FakeAIClient(analysis=answer())
    assert prompt.PROMPT_VERSION == "v2"
    monkeypatch.setattr(prompt, "PROMPT_VERSION", "v1")
    process(scenario, fake)
    settings.GEMINI_MODEL = "other-model"
    refresh(scenario, group)
    process(scenario, fake)
    monkeypatch.setattr(prompt, "PROMPT_VERSION", "v2")
    refresh(scenario, group)
    process(scenario, fake)
    assert fake.calls == 3
    assert [(row.model, row.prompt_version) for row in analyses(scenario.db)] == [
        (MODEL, "v1"),
        ("other-model", "v1"),
        ("other-model", "v2"),
    ]
    monkeypatch.setattr(prompt, "PROMPT_VERSION", "v1")
    assert client.get(endpoint).json()["prompt_version"] == "v1"
    settings.GEMINI_MODEL = "no-cache-yet"
    assert client.get(endpoint).json()["prompt_version"] == "v2"


def test_force_updates_existing_row_and_preserves_daily_spend(scenario):
    group = fail(scenario)
    fake = FakeAIClient(responses=[answer(), answer(summary="updated")])
    process(scenario, fake)
    original = analyses(scenario.db)[0]
    original_id, created, updated = original.id, original.created_at, original.updated_at
    refresh(scenario, group, force=True)
    assert process(scenario, fake).status == "done"
    (row,) = analyses(scenario.db)
    assert fake.calls == 2 and row.id == original_id and row.summary == "updated"
    assert row.created_at == created and row.updated_at >= updated
    assert row.attempts == 2


@pytest.mark.parametrize("exception,status", [(AIUnavailable, "queued"), (AIConfigError, "failed")])
def test_worker_errors_retry_or_stop_without_logging_secrets(
    scenario, settings, caplog, monkeypatch, exception, status
):
    group = fail(scenario)
    ctx = ai_analysis.build_context(scenario.db, group, scenario.failures()[0])
    sent = prompt.build_prompt(ctx)
    key = settings.GEMINI_API_KEY
    fake = FakeAIClient(error=exception(key + sent.system + sent.user))
    monkeypatch.setattr(worker.logger, "disabled", False)
    monkeypatch.setattr(ai_analysis.logger, "disabled", False)
    caplog.set_level(logging.INFO)
    job = process(scenario, fake)
    assert job.status == status and job.attempts == fake.calls == 1
    assert job.locked_at is None and not analyses(scenario.db)
    if status == "queued":
        assert job.run_after > datetime.now(UTC) and job.finished_at is None
    else:
        assert job.finished_at is not None
    assert "analyze_group" in caplog.text
    for secret in (key, sent.system, sent.user):
        assert secret not in caplog.text and secret not in job.last_error


def test_rejection_is_cached(scenario):
    group = fail(scenario)
    fake = FakeAIClient(analysis=answer(999))
    assert process(scenario, fake).status == "done"
    (row,) = analyses(scenario.db)
    assert row.status == "rejected" and row.attempts == fake.calls == 2
    assert (
        row.category
        is row.summary
        is row.likely_cause
        is row.next_step
        is row.model_confidence
        is None
    )
    assert row.errors == ["evidence_not_in_excerpt"] * 2
    assert not row.evidence_lines and not row.evidence_text
    refresh(scenario, group)
    assert process(scenario, fake).status == "done" and fake.calls == 2


def test_weak_answer_only_stores_safe_text_and_cache_follows_group_lifetime(scenario):
    group = fail(scenario)
    fake = FakeAIClient(analysis=answer(summary="password=not-for-storage"))
    process(scenario, fake)
    db = scenario.db
    (row,) = analyses(db)
    assert row.status == "weak" and row.summary == "password=[REDACTED:secret]"
    assert row.warnings == ["output_contained_secret"]
    db.delete(scenario.failures()[0])
    db.commit()
    assert row.failure_id is None and row.evidence_text == {"1": MESSAGE}
    db.delete(group)
    db.commit()
    assert not analyses(db)


def test_budget_defers_without_charging_queue_attempt(scenario, settings):
    settings.AI_MAX_CALLS_PER_DAY = 2
    fail(scenario)
    process(scenario, FakeAIClient(analysis=answer(999)))
    fail(scenario, name="test_other")
    fake = FakeAIClient(analysis=answer())
    job = process(scenario, fake)
    tomorrow = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(
        days=1
    )
    assert job.status == "queued" and job.run_after == tomorrow
    assert job.locked_at is None and job.attempts == fake.calls == 0
    assert len(analyses(scenario.db)) == 1


def test_last_budget_slot_cannot_be_spent_twice(scenario, settings):
    settings.AI_MAX_CALLS_PER_DAY = 1
    fail(scenario)
    fake = FakeAIClient(analysis=answer(999))
    process(scenario, fake)
    assert fake.calls == 1 and analyses(scenario.db)[0].status == "rejected"


def test_racing_handlers_share_one_call_and_row(scenario, clean_db):
    group_id = fail(scenario).id
    start = Barrier(2, timeout=10)
    fake = FakeAIClient(analysis=answer())

    def handle():
        with Session(clean_db) as db:
            start.wait()
            ai_analysis.analyze_group(db, {"group_id": group_id, "force": False}, lambda: fake)

    with ThreadPoolExecutor(max_workers=2) as pool:
        tasks = [pool.submit(handle) for _ in range(2)]
        for task in tasks:
            task.result(timeout=15)
    assert fake.calls == 1 and len(analyses(scenario.db)) == 1


def test_context_and_latest_nonempty_occurrence(scenario):
    group = fail(scenario)
    fail(scenario)
    fail(scenario)
    db = scenario.db
    db.add(FlakyScore(test_case_id=group.test_case_id, state="flaky", is_flaky=True, score=0.85))
    _, second, latest = scenario.failures()
    latest.excerpt = "  \n"
    second.excerpt = MESSAGE  # legacy unnumbered JUnit
    db.commit()
    ctx = ai_analysis.build_context(db, group, second)
    assert (ctx.repo, ctx.workflow, ctx.branch, ctx.occurrence_count) == (
        "example/shop",
        "CI",
        "main",
        3,
    )
    assert (ctx.flaky_state, ctx.flaky_score) == ("flaky", 0.85)
    assert ctx.test_name == "tests.test_cart::test_inventory" and ctx.variant == PY312
    assert ctx.error_message == MESSAGE and ctx.excerpt == [prompt.ExcerptLine(1, MESSAGE)]
    assert ctx.excerpt_source == "junit"
    process(scenario, FakeAIClient(analysis=answer()))
    assert analyses(db)[0].failure_id == second.id


def test_real_log_retains_original_line_numbers(scenario, client):
    run = scenario.run()
    scenario.job(run, "tests (3.11)", FLAKY_LOG)
    scenario.process(run)
    fake = FakeAIClient(analysis=answer(207))
    process(scenario, fake)
    assert "job: tests (3.11)" in fake.last_prompt.user
    assert "excerpt_source: CI job log\n" in fake.last_prompt.user
    assert "L207: E" in fake.last_prompt.user
    row = analyses(scenario.db)[0]
    assert row.excerpt_source == "log"
    assert "Simulated inventory sync timeout" in row.evidence_text["207"]
    data = client.get(f"/api/failure-groups/{row.failure_group_id}/analysis").json()
    assert data["excerpt_source"] == "log" and data["evidence"][0]["line"] == 207


def test_no_excerpt_finishes_without_call(scenario):
    fail(scenario, message="")
    fake = FakeAIClient(analysis=answer())
    assert process(scenario, fake).status == "done"
    assert not analyses(scenario.db) and fake.calls == 0


def test_api_manual_request_dedupes_and_returns_evidence(scenario, settings, client):
    group = fail(scenario)
    path = f"/api/failure-groups/{group.id}/analysis"
    listing = f"/api/repos/{group.repo_id}/failure-groups"
    assert client.get(path).status_code == 404
    assert client.get(listing).json()[0]["ai_status"] is None
    for request in (client.get, client.post):
        assert request("/api/failure-groups/999999/analysis").status_code == 404
    response = client.post(path)
    assert response.status_code == 202 and client.post(path).json() == response.json()
    (job,) = jobs(scenario.db)
    assert job.id == response.json()["job_id"] and job.payload == {
        "group_id": group.id,
        "force": True,
    }
    process(scenario, FakeAIClient(analysis=answer()))
    result = client.get(path)
    assert result.status_code == 200
    data = result.json()
    assert data["excerpt_source"] == "junit"
    assert data["evidence"] == [{"line": 1, "text": MESSAGE}]
    assert data["status"] == "verified" and data["model_confidence"] == 0.85
    assert "prompt_hash" not in data
    (item,) = client.get(listing).json()
    assert (item["ai_status"], item["ai_category"]) == ("verified", "timeout")
    settings.AI_ENABLED = False
    assert client.post(path).status_code == 409 and client.get(path).status_code == 200


def test_scripts_use_cache_and_respect_dry_run(scenario, settings, clean_db, monkeypatch, capsys):
    factory = sessionmaker(clean_db)
    monkeypatch.setattr(analyze_groups, "SessionLocal", factory)
    monkeypatch.setattr(show_groups, "SessionLocal", factory)
    cached = fail(scenario)
    process(scenario, FakeAIClient(analysis=answer()))
    settings.AI_ENABLED = False
    missing = fail(scenario, name="test_new")
    with pytest.raises(SystemExit):
        analyze_groups.main([])
    settings.AI_ENABLED = True
    analyze_groups.main(["--dry-run", "--limit", "1"])
    assert f"group_id={missing.id}" in capsys.readouterr().out
    assert len(jobs(scenario.db)) == 1
    analyze_groups.main([])
    analyze_groups.main([])
    assert [job.payload["group_id"] for job in jobs(scenario.db)] == [cached.id, missing.id]
    monkeypatch.setattr(sys, "argv", ["show_groups", str(cached.repo_id)])
    show_groups.main()
    assert "ai_status=verified  ai_category=timeout" in capsys.readouterr().out
