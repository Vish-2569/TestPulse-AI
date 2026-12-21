"""Reset, migrate and seed the end-to-end test database: python -m scripts.seed_e2e

A small deterministic scenario for Playwright (see docs/e2e-testing.md). Times are relative to the
database clock so the overview's day windows always contain the runs. Failures are grouped, scored
and categorised by the real pipeline; only the two AI answers are stored directly. No GitHub or
Gemini calls: AI is disabled and every failing run has test results, so no job logs are fetched.
Refuses to run unless the database name ends with "_e2e", and while another E2E run holds the
run lock (scripts.e2e_lock). With --hold (used by Playwright's global setup) it keeps the lock
after seeding until its stdin closes, i.e. for the whole test run, and keeps the seeded worker
heartbeat fresh meanwhile (no worker runs in E2E), so the "worker stale" banner never shows.
"""

import argparse
import hashlib
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy.exc import OperationalError

from scripts.e2e_env import E2E_MODEL, apply_e2e_environment, require_e2e
from scripts.e2e_lock import (
    EXIT_IN_PROGRESS,
    EXIT_UNREACHABLE,
    E2ERunInProgress,
    e2e_lock,
    is_unreachable,
    unreachable_message,
)

BACKEND = Path(__file__).resolve().parents[1]
PY311, PY312 = "py3.11", "py3.12"
VARIANTS = (PY311, PY312)
REPO = {"github_id": 990_001, "owner": "acme", "name": "shop-e2e", "default_branch": "main"}

TESTS = {
    "total": ("tests.test_cart", "test_total_includes_quantities"),
    "discount": ("tests.test_cart", "test_discount_can_be_changed"),
    "flaky": ("tests.test_inventory", "test_inventory_sync_is_flaky"),
    "tax": ("tests.test_checkout", "test_receipt_preview_escapes_html"),
    "babel": ("tests.test_i18n", "test_locale_formatting"),
}
XSS_IMG = "<img src=x onerror=alert(1)>"
XSS_SCRIPT = "<script>alert(1)</script>"
MESSAGES = {
    "discount": "AssertionError: assert 4.5 == 6\n +  where 4.5 = Cart.total()\ntests/test_cart.py:42: AssertionError",
    "flaky": "Failed: Timeout (>2.0s) from pytest-timeout.\ntests/test_inventory.py:18: Failed",
    "tax": (
        f"AssertionError: receipt preview contains unescaped HTML: {XSS_IMG} {XSS_SCRIPT}\n"
        f"assert '{XSS_IMG}' == '&lt;img src=x onerror=alert(1)&gt;'\n"
        "tests/test_checkout.py:77: AssertionError"
    ),
    "babel": (
        "ModuleNotFoundError: No module named 'babel'\n"
        "ImportError while importing test module 'tests/test_i18n.py'."
    ),
}


@dataclass(frozen=True)
class RunSpec:
    number: int
    hours_ago: float
    commit: str
    conclusion: str
    branch: str = "main"
    event: str = "push"
    attempt: int = 1
    failing: dict[str, tuple[str, ...]] = field(default_factory=dict)


# Oldest first. Run 5 is re-run on the same commit: attempt 1 fails, attempt 2 passes.
RUNS = [
    RunSpec(1, 216, "c1", "success"),
    RunSpec(2, 192, "c2", "failure", failing={"discount": VARIANTS}),
    RunSpec(3, 168, "c3", "success"),
    RunSpec(4, 144, "c4", "failure", failing={"flaky": (PY311,)}),
    RunSpec(5, 120, "c5", "failure", failing={"flaky": (PY312,)}),
    RunSpec(5, 119, "c5", "success", attempt=2),
    RunSpec(6, 96, "c6", "success"),
    RunSpec(7, 72, "c7", "failure", failing={"babel": VARIANTS, "flaky": (PY311,)}),
    RunSpec(8, 48, "c8", "failure", failing={"flaky": (PY312,)}),  # known flaky only
    RunSpec(9, 24, "c9", "success"),  # passing
    RunSpec(
        10,
        12,
        "c10",
        "failure",
        branch="scenario/checkout-rounding",
        event="pull_request",
        failing={"tax": VARIANTS},  # a new failure on a branch
    ),
    RunSpec(11, 6, "c11", "success", branch="scenario/docs-refresh"),
]
RESOLVED_HOURS_AGO = 150  # the discount fix, after run 2 and before any later run

# Stored AI answers (the E2E API treats E2E_MODEL as the current model).
AI_ANSWERS = {
    "tax": {
        "status": "verified",
        "category": "test_assertion",
        "summary": f"The receipt preview renders {XSS_IMG} without escaping it.",
        "likely_cause": "The preview template inserts the item name as raw HTML.",
        "next_step": "Escape the item name before rendering the preview.",
        "warnings": [],
        "confidence": 0.92,
    },
    "babel": {
        "status": "weak",
        "category": "dependency",
        "summary": "The babel package is not installed in the test environment.",
        "likely_cause": "babel was removed from requirements-dev.txt.",
        "next_step": "Add babel back to requirements-dev.txt and re-run the tests.",
        "warnings": ["ungrounded_reference:requirements-dev.txt"],
        "confidence": 0.61,
    },
}


def sha(commit: str) -> str:
    # A deterministic fake commit SHA, not a security use.
    return hashlib.sha1(f"e2e-{commit}".encode(), usedforsecurity=False).hexdigest()


class NoGitHub:
    """Grouping only calls GitHub for runs without test results; the seed has none."""

    rate_limit_remaining = None

    def __getattr__(self, name):
        raise RuntimeError(f"seed_e2e must not call GitHub ({name})")


def reset_database(url: str) -> None:
    """Drop and recreate the schema (e2e_lock has already created the database if needed)."""
    from sqlalchemy import create_engine, text

    require_e2e(url)
    engine = create_engine(url, isolation_level="AUTOCOMMIT")
    with engine.connect() as connection:
        connection.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        connection.execute(text("CREATE SCHEMA public"))
    engine.dispose()


def migrate() -> None:
    from alembic.config import Config

    from alembic import command

    command.upgrade(Config(str(BACKEND / "alembic.ini")), "head")


def _excerpt_lines(excerpt: str) -> dict[int, str]:
    lines = {}
    for raw in excerpt.splitlines():
        match = re.match(r"^ *(\d+) \| (.*)$", raw)
        if match:
            lines[int(match[1])] = match[2]
    return lines


def seed() -> dict[str, int]:
    from sqlalchemy import delete, func, select
    from sqlalchemy.orm import Session

    from app import models
    from app.ai.prompt import PROMPT_VERSION
    from app.db import SessionLocal
    from app.services.ai_analysis import analyze_group
    from app.services.failure_grouping import process_run_failures
    from app.services.flaky import score_repository

    with SessionLocal() as db:
        db: Session
        now: datetime = db.scalar(select(func.now()))
        repo = models.Repository(**REPO)
        db.add(repo)
        db.flush()
        cases = {}
        for key, (classname, name) in TESTS.items():
            case = models.TestCase(
                repo_id=repo.id,
                classname=classname,
                name=name,
                file=classname.replace(".", "/") + ".py",
                first_seen_at=now - timedelta(days=10),
            )
            db.add(case)
            cases[key] = case
        db.flush()

        runs = []
        job_id = 970_000
        for spec in RUNS:
            created = now - timedelta(hours=spec.hours_ago)
            duration = 95 + spec.number * 4
            run = models.WorkflowRun(
                repo_id=repo.id,
                github_run_id=980_000 + spec.number,
                run_number=spec.number,
                run_attempt=spec.attempt,
                workflow_name="CI",
                head_sha=sha(spec.commit),
                head_branch=spec.branch,
                event=spec.event,
                status="completed",
                conclusion=spec.conclusion,
                created_at=created,
                started_at=created + timedelta(seconds=4),
                completed_at=created + timedelta(seconds=4 + duration),
                duration_s=duration,
                github_updated_at=created + timedelta(seconds=4 + duration),
                tests_checked_at=created + timedelta(seconds=10 + duration),
            )
            db.add(run)
            db.flush()
            for variant in VARIANTS:
                job_id += 1
                failed = any(variant in variants for variants in spec.failing.values())
                db.add(
                    models.Job(
                        run_id=run.id,
                        github_job_id=job_id,
                        name=f"tests ({variant.removeprefix('py')})",
                        status="completed",
                        conclusion="failure" if failed else "success",
                        started_at=run.started_at,
                        completed_at=run.started_at + timedelta(seconds=duration - 5),
                        failed_step="Run pytest" if failed else None,
                    )
                )
                for index, (key, case) in enumerate(cases.items()):
                    status = "failed" if variant in spec.failing.get(key, ()) else "passed"
                    db.add(
                        models.TestResult(
                            test_case_id=case.id,
                            run_id=run.id,
                            variant=variant,
                            status=status,
                            duration_ms=20 + index * 15 + (5 if variant == PY312 else 0),
                            failure_type="AssertionError" if status == "failed" else None,
                            failure_message=MESSAGES[key] if status == "failed" else None,
                        )
                    )
            runs.append(run)
        db.commit()

        # The real grouping pipeline, oldest run first, as the worker would do it.
        for run in runs:
            if run.conclusion == "failure":
                process_run_failures(db, NoGitHub(), repo, run)
        groups = {
            key: db.scalars(
                select(models.FailureGroup).where(models.FailureGroup.test_case_id == case.id)
            ).one()
            for key, case in cases.items()
            if key in ("discount", "flaky", "tax", "babel")
        }
        discount = groups["discount"]
        discount.status = "resolved"
        discount.resolved_at = now - timedelta(hours=RESOLVED_HOURS_AGO)
        db.commit()

        score_repository(db, repo)
        # Rules for every group (AI is disabled, so analyze_group stores only the rules row).
        for group in groups.values():
            analyze_group(db, {"group_id": group.id})
        for key, answer in AI_ANSWERS.items():
            group = groups[key]
            failure = db.scalars(
                select(models.Failure)
                .join(models.WorkflowRun, models.WorkflowRun.id == models.Failure.run_id)
                .where(models.Failure.group_id == group.id)
                .order_by(models.WorkflowRun.created_at.desc(), models.Failure.id.desc())
                .limit(1)
            ).one()
            lines = _excerpt_lines(failure.excerpt)
            cited = [1, 2] if key == "tax" else [1]
            db.add(
                models.AIAnalysis(
                    failure_group_id=group.id,
                    failure_id=failure.id,
                    source="ai",
                    excerpt_source="junit",
                    status=answer["status"],
                    category=answer["category"],
                    summary=answer["summary"],
                    likely_cause=answer["likely_cause"],
                    next_step=answer["next_step"],
                    evidence_lines=cited,
                    evidence_text={str(n): lines[n] for n in cited},
                    model_confidence=answer["confidence"],
                    warnings=answer["warnings"],
                    errors=[],
                    attempts=1,
                    model=E2E_MODEL,
                    prompt_version=PROMPT_VERSION,
                    prompt_hash=hashlib.sha256(f"e2e-{key}".encode()).hexdigest(),
                    input_tokens=900,
                    output_tokens=120,
                    latency_ms=1200,
                )
            )
        # Grouping queued analysis jobs; no worker runs against this database.
        db.execute(delete(models.IngestJob))
        # Readiness wants a worker heartbeat; record one so the dashboard shows "API online".
        db.add(
            models.WorkerHeartbeat(
                worker_id=E2E_WORKER_ID,
                hostname="e2e-seed",
                pid=0,
                started_at=now,
                last_seen_at=now,
            )
        )
        db.commit()
        return {
            "runs": len(runs),
            "groups": len(groups),
            "open_groups": sum(group.status == "open" for group in groups.values()),
            "ai_analyses": len(AI_ANSWERS),
        }


READY = "E2E_SEEDED"
E2E_WORKER_ID = "00000000-0000-0000-0000-00000000e2e0"
HEARTBEAT_SECONDS = 15


def hold_until_stdin_closes() -> None:
    """Wait for stdin to close, refreshing the seeded worker heartbeat every 15 s meanwhile."""
    import threading

    from sqlalchemy import func, update

    from app import models
    from app.db import SessionLocal

    closed = threading.Event()
    threading.Thread(target=lambda: (sys.stdin.read(), closed.set()), daemon=True).start()
    while not closed.wait(HEARTBEAT_SECONDS):
        with SessionLocal() as db:
            db.execute(
                update(models.WorkerHeartbeat)
                .where(models.WorkerHeartbeat.worker_id == E2E_WORKER_ID)
                .values(last_seen_at=func.now())
            )
            db.commit()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--hold", action="store_true", help="keep the run lock until stdin closes (Playwright)"
    )
    args = parser.parse_args()
    url = apply_e2e_environment()
    name = require_e2e(url)
    try:
        with e2e_lock(url):
            reset_database(url)
            migrate()
            summary = seed()
            print(f"Seeded {name}: " + ", ".join(f"{k}={v}" for k, v in summary.items()))
            if args.hold:
                print(READY, flush=True)
                # Released when Playwright closes our stdin, or exits or crashes and the pipe closes.
                hold_until_stdin_closes()
    except E2ERunInProgress as exc:
        print(exc, file=sys.stderr)
        sys.exit(EXIT_IN_PROGRESS)
    except OperationalError as exc:
        if not is_unreachable(exc):
            raise
        print(unreachable_message(url), file=sys.stderr)
        sys.exit(EXIT_UNREACHABLE)


if __name__ == "__main__":
    main()
