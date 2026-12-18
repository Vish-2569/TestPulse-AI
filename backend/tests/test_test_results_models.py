from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models, schemas


@pytest.fixture
def db(clean_db):
    with Session(clean_db) as session:
        yield session


@pytest.fixture
def repo(db):
    repository = models.Repository(github_id=101, owner="example", name="shop")
    db.add(repository)
    db.commit()
    return repository


@pytest.fixture
def run(db, repo):
    workflow_run = models.WorkflowRun(
        repo_id=repo.id,
        github_run_id=501,
        workflow_name="CI",
        head_sha="a" * 40,
        event="push",
        status="completed",
        created_at=datetime.now(UTC),
    )
    db.add(workflow_run)
    db.commit()
    return workflow_run


@pytest.fixture
def case(db, repo):
    test_case = models.TestCase(
        repo_id=repo.id,
        classname="tests.test_cart",
        name="test_empty_cart",
        file="tests/test_cart.py",
    )
    db.add(test_case)
    db.commit()
    return test_case


def test_two_variants_for_same_run(db, repo, case, run):
    case.results.extend(
        [
            models.TestResult(run_id=run.id, variant="test-results-py3.11", status="passed"),
            models.TestResult(
                run_id=run.id,
                variant="test-results-py3.12",
                status="failed",
                duration_ms=73,
                failure_type="AssertionError",
                failure_message="Expected an empty cart",
            ),
        ]
    )
    db.commit()

    assert repo.test_cases == [case]
    assert len(case.results) == 2
    assert {result.variant: result.status for result in run.test_results} == {
        "test-results-py3.11": "passed",
        "test-results-py3.12": "failed",
    }
    assert schemas.TestCaseOut.model_validate(case).first_seen_at.utcoffset() is not None
    failed = next(result for result in case.results if result.status == "failed")
    assert failed.created_at.utcoffset() is not None
    assert schemas.TestResultOut.model_validate(failed).duration_ms == 73


def test_duplicate_variant_is_rejected(db, case, run):
    keys = {"test_case_id": case.id, "run_id": run.id, "variant": "test-results-py3.11"}
    db.add(models.TestResult(**keys, status="passed"))
    db.commit()
    db.add(models.TestResult(**keys, status="failed"))
    with pytest.raises(IntegrityError) as error:
        db.commit()
    assert error.value.orig.diag.constraint_name == "uq_test_results_case_run_variant"


def test_case_identity_is_scoped_to_repository(db, case):
    identity = {"classname": case.classname, "name": case.name}
    db.add(models.TestCase(repo_id=case.repo_id, **identity))
    with pytest.raises(IntegrityError) as error:
        db.commit()
    assert error.value.orig.diag.constraint_name == "uq_test_cases_repo_class_name"
    db.rollback()

    other = models.Repository(github_id=102, owner="example", name="other-shop")
    other.test_cases.append(models.TestCase(**identity))
    db.add(other)
    db.commit()
    assert other.test_cases[0].repo_id != case.repo_id


def test_database_rejects_unknown_status(db, case, run):
    db.add(models.TestResult(test_case_id=case.id, run_id=run.id, variant="ci", status="weird"))
    with pytest.raises(IntegrityError) as error:
        db.commit()
    assert error.value.orig.diag.constraint_name == "ck_test_results_status"


def test_delete_run_keeps_case(db, case, run):
    case_id = case.id
    db.add(models.TestResult(test_case_id=case_id, run_id=run.id, variant="ci", status="skipped"))
    db.commit()
    db.delete(run)
    db.commit()
    assert db.scalar(select(models.TestResult.id)) is None
    assert db.get(models.TestCase, case_id) is not None


def test_delete_repo_removes_cases_and_results(db, repo, case, run):
    db.add(models.TestResult(test_case_id=case.id, run_id=run.id, variant="ci", status="error"))
    db.commit()
    db.delete(repo)
    db.commit()
    assert db.scalar(select(models.TestCase.id)) is None
    assert db.scalar(select(models.TestResult.id)) is None


def test_parametrized_name_and_long_failure_message_round_trip(db, repo, run):
    name = "test_out_of_range_discount_raises_value_error[-1]"
    message = "x" * 4000
    test_case = models.TestCase(repo_id=repo.id, name=name)
    test_case.results.append(
        models.TestResult(run_id=run.id, variant="ci", status="failed", failure_message=message)
    )
    db.add(test_case)
    db.commit()
    db.expunge_all()

    stored = db.scalars(select(models.TestCase)).one()
    assert stored.classname == ""
    assert stored.name == name
    assert stored.results[0].failure_message == message
