import json
import random
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app import models
from app.clustering import cluster_signatures, cluster_text, pairwise_scores
from app.config import get_settings
from app.junit_parser import parse_junit
from app.normalise import build_signature
from app.queue import enqueue
from app.services.group_clusters import recluster_repository
from app.worker import run_once
from tests.perf import best_of

FIXTURES = Path(__file__).parent / "fixtures"
REFUSED = "ConnectionRefusedError: [Errno <N>] Connection refused"


def eps() -> float:
    return get_settings().CLUSTER_EPS


def test_cluster_text_drops_location_lines():
    signature = f"{REFUSED}\napp/db.py:<N>: in connect\ntests/test_a.py:<N>: ConnectionRefusedError"
    assert cluster_text(signature) == REFUSED
    only_locations = "tests/test_a.py:<N>: Failed"
    assert cluster_text(only_locations) == only_locations


def test_same_cause_in_different_tests_forms_one_cluster():
    signatures = [
        f"{REFUSED}\ntests/test_orders.py:<N>: ConnectionRefusedError",
        f"{REFUSED}\napp/db.py:<N>: in connect\ntests/test_invoices.py:<N>: ConnectionRefusedError",
        f'{REFUSED}\nFile "tests/conftest.py", line <N>, in db_session',
    ]
    labels = cluster_signatures(signatures, eps=eps())
    assert labels[0] != -1
    assert len(set(labels)) == 1


def test_different_missing_keys_stay_apart():
    labels = cluster_signatures(
        [
            "KeyError: 'user_id'\napp/profile.py:<N>: KeyError",
            "KeyError: 'order_id'\napp/webhooks.py:<N>: KeyError",
        ],
        eps=eps(),
    )
    assert labels == [-1, -1]


@pytest.mark.parametrize("signatures", [[], ["KeyError: 'user_id'"]])
def test_tiny_inputs_are_unclustered(signatures):
    assert cluster_signatures(signatures, eps=eps()) == [-1] * len(signatures)


def test_empty_signatures_do_not_raise():
    assert cluster_signatures(["", ""], eps=eps()) == [-1, -1]


def test_clustering_is_deterministic():
    signatures, _ = load_labelled()
    assert cluster_signatures(signatures, eps=eps()) == cluster_signatures(signatures, eps=eps())


def load_labelled():
    data = json.loads(
        (FIXTURES / "clustering" / "labelled_failures.json").read_text(encoding="utf-8")
    )
    return [item["signature"] for item in data["failures"]], [
        item["label"] for item in data["failures"]
    ]


def test_labelled_set_meets_target():
    signatures, labels = load_labelled()
    scores = pairwise_scores(labels, cluster_signatures(signatures, eps=eps()))
    assert scores["f1"] >= 0.80
    assert scores["recall"] == 1.0


def test_labelled_set_is_well_formed():
    data = json.loads(
        (FIXTURES / "clustering" / "labelled_failures.json").read_text(encoding="utf-8")
    )
    labels = [item["label"] for item in data["failures"]]
    sizes = sorted(labels.count(label) for label in set(labels) if labels.count(label) > 1)
    assert 35 <= len(labels) <= 45
    assert 5 <= len(sizes) <= 7 and all(3 <= size <= 6 for size in sizes)
    assert all(item["why"].strip() and item["signature"].strip() for item in data["failures"])


def test_pairwise_scores():
    perfect = pairwise_scores(["a", "a", "b"], [0, 0, -1])
    assert (perfect["precision"], perfect["recall"], perfect["f1"]) == (1.0, 1.0, 1.0)
    assert perfect["adjusted_rand_index"] == 1.0
    # Two unclustered items never count as a predicted pair.
    none = pairwise_scores(["a", "a"], [-1, -1])
    assert (none["precision"], none["recall"], none["f1"]) == (0.0, 0.0, 0.0)
    merged = pairwise_scores(["a", "a", "b"], [0, 0, 0])
    assert merged["precision"] == pytest.approx(1 / 3)
    assert merged["recall"] == 1.0


def test_real_fixture_failures_do_not_cluster():
    wanted = [
        ("main_flaky_failed.xml", "test_inventory_sync_is_flaky"),
        ("assertion_bug.xml", "test_discount_can_be_changed_or_cleared"),
        ("timeout.xml", "test_inventory_api_responds"),
        ("missing_dependency.xml", "tests.test_money"),
    ]
    signatures = []
    for filename, name in wanted:
        cases = parse_junit((FIXTURES / "junit" / filename).read_bytes())
        signatures.append(build_signature(next(c.failure_message for c in cases if c.name == name)))
    assert cluster_signatures(signatures, eps=eps()) == [-1, -1, -1, -1]


@pytest.mark.perf
def test_two_thousand_signatures_are_fast():
    rng = random.Random(7)
    words = ["timeout", "refused", "missing", "invalid", "denied", "corrupt", "empty", "stale"]
    signatures = [
        f"{rng.choice(['ValueError', 'KeyError', 'OSError', 'RuntimeError'])}: "
        f"{rng.choice(words)} {rng.choice(words)} in field_{index % 97}\n"
        f"tests/test_{index}.py:<N>: Failed"
        for index in range(2000)
    ]
    runs = []
    elapsed = best_of(lambda: runs.append(cluster_signatures(signatures, eps=eps())))
    # Best of 3 is typically about 0.7 s for 2,000 signatures on a busy laptop; 3 s is
    # about 4x that, while a quadratic Python loop over all pairs would take far longer.
    assert elapsed < 3.0
    assert len(runs[-1]) == 2000


def add_group(db, repo, number, signature, status="open"):
    group = models.FailureGroup(
        repo_id=repo.id,
        fingerprint=f"{number:016x}",
        kind="test",
        title=signature.splitlines()[0][:200],
        signature=signature,
        status=status,
    )
    db.add(group)
    db.flush()
    return group


def test_recluster_repository(clean_db):
    with Session(clean_db) as db:
        repo = models.Repository(github_id=11, owner="example", name="shop")
        db.add(repo)
        db.flush()
        lone = add_group(db, repo, 1, "KeyError: 'user_id'\napp/profile.py:<N>: KeyError")
        refused = [
            add_group(db, repo, 2, f"{REFUSED}\ntests/test_orders.py:<N>: ConnectionRefusedError"),
            add_group(
                db, repo, 3, f"{REFUSED}\ntests/test_invoices.py:<N>: ConnectionRefusedError"
            ),
            add_group(db, repo, 4, f"{REFUSED}\ntests/test_reports.py:<N>: ConnectionRefusedError"),
        ]
        resolved = add_group(db, repo, 5, f"{REFUSED}\ntests/test_old.py:<N>: X", status="resolved")
        resolved.cluster_id = lone.id
        db.commit()

        summary = recluster_repository(db, repo)
        assert summary == {"groups": 4, "clusters": 1, "clustered_groups": 3}
        smallest = min(group.id for group in refused)
        assert [group.cluster_id for group in refused] == [smallest] * 3
        assert lone.cluster_id is None
        assert resolved.cluster_id is None

        before = dict(
            db.execute(select(models.FailureGroup.id, models.FailureGroup.cluster_id)).all()
        )
        assert recluster_repository(db, repo) == summary
        after = dict(
            db.execute(select(models.FailureGroup.id, models.FailureGroup.cluster_id)).all()
        )
        assert after == before


def test_worker_queues_clustering_only_for_new_groups(clean_db, fake_github):
    factory = sessionmaker(clean_db)
    flaky = "E   Failed: Simulated inventory sync timeout\ntests/test_flaky.py:11: Failed"
    with Session(clean_db) as db:
        repo = models.Repository(github_id=12, owner="example", name="shop")
        db.add(repo)
        db.flush()
        case = models.TestCase(repo_id=repo.id, classname="tests.test_flaky", name="test_sync")
        db.add(case)
        runs = []
        for number in (1, 2):
            run = models.WorkflowRun(
                repo_id=repo.id,
                github_run_id=7000 + number,
                workflow_name="CI",
                head_sha=f"{number:040x}",
                head_branch="main",
                event="push",
                status="completed",
                conclusion="failure",
                created_at=datetime(2026, 1, number, tzinfo=UTC),
            )
            db.add(run)
            db.flush()
            db.add(
                models.TestResult(
                    test_case_id=case.id,
                    run_id=run.id,
                    variant="py3.12",
                    status="failed",
                    failure_message=flaky,
                )
            )
            runs.append(run)
        db.commit()
        clustering = select(models.IngestJob).filter_by(type="cluster_groups")

        enqueue(db, "group_failures", {"run_id": runs[0].id})
        assert run_once(factory, lambda: fake_github)
        (job,) = db.scalars(clustering).all()
        assert job.payload == {"repo_id": repo.id}
        # The new group also queued its (rules-only, AI disabled) analysis job first.
        assert run_once(factory, lambda: fake_github)
        assert run_once(factory, lambda: fake_github)
        db.refresh(job)
        assert job.status == "done"
        analysis = db.scalars(select(models.IngestJob).filter_by(type="analyze_group")).one()
        assert analysis.status == "done"

        enqueue(db, "group_failures", {"run_id": runs[1].id})
        assert run_once(factory, lambda: fake_github)
        assert len(db.scalars(clustering).all()) == 1
        assert db.scalars(select(models.FailureGroup)).one().occurrence_count == 2
        assert not run_once(factory, lambda: fake_github)
