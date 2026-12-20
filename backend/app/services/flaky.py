"""Classify each test as flaky, failing, stable or lacking data."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from itertools import pairwise

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.models import FlakyScore, Repository, TestCase, TestResult, WorkflowRun
from app.services.repo_summary import html_url

FAILURE_STATUSES = {"failed", "error"}
STATES = ("flaky", "failing", "stable", "insufficient_data")


@dataclass
class ScoreResult:
    state: str
    is_flaky: bool
    score: float
    runs_considered: int
    failures: int
    flips: int
    flip_rate: float | None
    same_commit_flaky_count: int
    flaky_commits: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)


def _plural(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


@dataclass
class Analysis:
    """What the scorer sees for one test: run-level outcomes on one branch, oldest first."""

    run_failed: dict[int, bool]
    commit_outcomes: dict[str, set[bool]]
    runs: int
    failures: int
    flips: int
    exact_flip_rate: float | None
    flip_rate: float | None
    # Full SHAs of commits that both passed and failed, in the order first seen.
    mixed_commits: list[str]


def analyse(results: Iterable[Mapping]) -> Analysis:
    """Aggregate results exactly as the scorer does.

    Each result needs run_id, run_created_at, head_sha and status. Skipped results are
    ignored, failed and error both count as failures, and a run fails if any variant failed.
    """
    executed = sorted(
        (row for row in results if row["status"] != "skipped"),
        key=lambda row: (row["run_created_at"], row["run_id"]),
    )
    run_failed: dict[int, bool] = {}
    commit_outcomes: dict[str, set[bool]] = {}
    for row in executed:
        failed = row["status"] in FAILURE_STATUSES
        run_failed[row["run_id"]] = run_failed.get(row["run_id"], False) or failed
        commit_outcomes.setdefault(row["head_sha"], set()).add(failed)
    statuses = list(run_failed.values())
    runs = len(statuses)
    flips = sum(previous != current for previous, current in pairwise(statuses))
    exact_flip_rate = flips / (runs - 1) if runs >= 2 else None
    return Analysis(
        run_failed=run_failed,
        commit_outcomes=commit_outcomes,
        runs=runs,
        failures=sum(statuses),
        flips=flips,
        exact_flip_rate=exact_flip_rate,
        flip_rate=None if exact_flip_rate is None else round(exact_flip_rate, 4),
        mixed_commits=[sha for sha, seen in commit_outcomes.items() if seen == {True, False}],
    )


def score_test(
    results: Iterable[Mapping], settings: Settings, *, branch: str = "main"
) -> ScoreResult:
    """Score one test from its results on one branch (see analyse for the input)."""
    analysis = analyse(results)
    statuses = list(analysis.run_failed.values())
    runs, failures, flips = analysis.runs, analysis.failures, analysis.flips
    exact_flip_rate, flip_rate = analysis.exact_flip_rate, analysis.flip_rate
    # Commits appear in the order they were first seen.
    flaky_commits = [sha[:7] for sha in analysis.mixed_commits]
    same_commit = len(flaky_commits)

    flips_flaky = (
        flips >= settings.FLAKY_MIN_FLIPS
        and exact_flip_rate is not None
        and exact_flip_rate >= settings.FLAKY_FLIP_THRESHOLD
        and failures >= settings.FLAKY_MIN_FAILURES
        and runs >= settings.FLAKY_MIN_RUNS
    )
    streak = settings.FAILING_STREAK
    if same_commit >= 1 or flips_flaky:
        state = "flaky"
    elif runs >= streak and all(statuses[-streak:]):
        state = "failing"
    elif runs < settings.FLAKY_MIN_RUNS:
        state = "insufficient_data"
    else:
        state = "stable"

    score = 0.0
    if state != "stable":
        score = round(0.6 * min(1, same_commit / 2) + 0.4 * min(1, (flip_rate or 0) / 0.5), 3)

    reasons = [f"Passed and failed on the same commit {sha}" for sha in flaky_commits[:3]]
    if same_commit > 3:
        reasons.append(f"Also mixed results on {_plural(same_commit - 3, 'other commit')}")
    if state == "flaky" and flips:
        reasons.append(f"Flip rate {flip_rate:.2f} over {runs} runs ({_plural(flips, 'flip')})")
    elif state == "failing":
        reasons.append(f"Failed in each of the last {streak} runs")
    elif state == "insufficient_data":
        reasons.append(
            f"No runs on {branch} yet"
            if runs == 0
            else f"Only {_plural(runs, 'run')} on {branch} so far"
        )
    elif state == "stable":
        reasons.append(
            f"Consistent results over {runs} runs on {branch}"
            if flips == 0
            else f"Changed status {_plural(flips, 'time')} over {runs} runs, "
            "never on the same commit"
        )

    return ScoreResult(
        state=state,
        is_flaky=state == "flaky",
        score=score,
        runs_considered=runs,
        failures=failures,
        flips=flips,
        flip_rate=flip_rate,
        same_commit_flaky_count=same_commit,
        flaky_commits=flaky_commits,
        reasons=reasons,
    )


def window_runs(repo: Repository, settings: Settings):
    """The scorer's window: the newest FLAKY_WINDOW_RUNS default-branch runs with test results."""
    return (
        select(WorkflowRun.id)
        .where(
            WorkflowRun.repo_id == repo.id,
            WorkflowRun.head_branch == repo.default_branch,
            select(TestResult.id).where(TestResult.run_id == WorkflowRun.id).exists(),
        )
        .order_by(WorkflowRun.created_at.desc(), WorkflowRun.id.desc())
        .limit(settings.FLAKY_WINDOW_RUNS)
        .subquery()
    )


def score_repository(db: Session, repo: Repository) -> dict[str, int]:
    settings = get_settings()
    branch = repo.default_branch
    window = window_runs(repo, settings)
    rows = db.execute(
        select(
            TestResult.test_case_id,
            TestResult.status,
            WorkflowRun.id.label("run_id"),
            WorkflowRun.created_at.label("run_created_at"),
            WorkflowRun.head_sha,
        )
        .join(WorkflowRun, WorkflowRun.id == TestResult.run_id)
        .where(TestResult.run_id.in_(select(window.c.id)))
    ).mappings()
    results_by_case: dict[int, list] = {}
    for row in rows:
        results_by_case.setdefault(row["test_case_id"], []).append(row)

    # Score every case so tests that left the window get an up-to-date state.
    case_ids = db.scalars(select(TestCase.id).where(TestCase.repo_id == repo.id)).all()
    summary = {"tests_scored": len(case_ids), **dict.fromkeys(STATES, 0)}
    scores = []
    for case_id in case_ids:
        result = score_test(results_by_case.get(case_id, []), settings, branch=branch)
        summary[result.state] += 1
        scores.append({"test_case_id": case_id, **vars(result)})

    if scores:
        statement = insert(FlakyScore).values(scores)
        updates = {key: statement.excluded[key] for key in scores[0] if key != "test_case_id"}
        db.execute(
            statement.on_conflict_do_update(
                index_elements=[FlakyScore.test_case_id],
                set_={**updates, "computed_at": func.now()},
            )
        )
    db.commit()
    return summary


def thresholds(settings: Settings) -> dict[str, int | float]:
    return {
        "min_runs": settings.FLAKY_MIN_RUNS,
        "min_flips": settings.FLAKY_MIN_FLIPS,
        "min_flip_rate": settings.FLAKY_FLIP_THRESHOLD,
        "min_failures": settings.FLAKY_MIN_FAILURES,
        "window_runs": settings.FLAKY_WINDOW_RUNS,
        "failing_streak": settings.FAILING_STREAK,
    }


def test_evidence(db: Session, repo: Repository, test_case_id: int) -> dict:
    """Why the scorer gives this verdict, recomputed now from the scorer's own window and logic."""
    settings = get_settings()
    window = window_runs(repo, settings)
    rows = (
        db.execute(
            select(
                TestResult.status,
                TestResult.variant,
                WorkflowRun.id.label("run_id"),
                WorkflowRun.created_at.label("run_created_at"),
                WorkflowRun.head_sha,
                WorkflowRun.github_run_id,
                WorkflowRun.run_number,
                WorkflowRun.run_attempt,
            )
            .join(WorkflowRun, WorkflowRun.id == TestResult.run_id)
            .where(
                TestResult.test_case_id == test_case_id, TestResult.run_id.in_(select(window.c.id))
            )
        )
        .mappings()
        .all()
    )
    analysis = analyse(rows)
    verdict = score_test(rows, settings, branch=repo.default_branch)
    meta = {row["run_id"]: row for row in rows}
    same_commit = []
    for sha in analysis.mixed_commits:
        commit_runs = sorted(
            (run_id for run_id in analysis.run_failed if meta[run_id]["head_sha"] == sha),
            key=lambda run_id: (meta[run_id]["run_created_at"], run_id),
        )
        runs = [
            {
                "run_id": run_id,
                "run_number": meta[run_id]["run_number"],
                "github_run_id": meta[run_id]["github_run_id"],
                "html_url": html_url(
                    repo, meta[run_id]["github_run_id"], meta[run_id]["run_attempt"]
                ),
                "failed": analysis.run_failed[run_id],
                "results": sorted(
                    (
                        {"variant": row["variant"], "status": row["status"]}
                        for row in rows
                        if row["run_id"] == run_id
                    ),
                    key=lambda result: result["variant"],
                ),
            }
            for run_id in commit_runs
        ]
        # Results, not runs: like the scorer, one variant passing and another failing on the
        # same commit is mixed evidence too.
        statuses = [
            row["status"] for row in rows if row["head_sha"] == sha and row["status"] != "skipped"
        ]
        same_commit.append(
            {
                "sha": sha,
                "short_sha": sha[:7],
                "passed": sum(status not in FAILURE_STATUSES for status in statuses),
                "failed": sum(status in FAILURE_STATUSES for status in statuses),
                "run_numbers": [run["run_number"] for run in runs],
                "runs": runs,
            }
        )
    return {
        "branch": repo.default_branch,
        "state": verdict.state,
        "score": verdict.score,
        "runs": analysis.runs,
        "failures": analysis.failures,
        "flips": analysis.flips,
        "flip_rate": analysis.flip_rate,
        "same_commit": same_commit,
        "thresholds": thresholds(settings),
        "reasons": verdict.reasons,
    }
