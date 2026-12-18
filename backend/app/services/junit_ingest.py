import io
import zipfile
import zlib
from fnmatch import fnmatch
from pathlib import PureWindowsPath

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.orm import Session

from app import models
from app.config import get_settings
from app.github_client import (
    ArtifactTooLarge,
    GitHubClient,
    GitHubError,
    RateLimitLow,
    check_rate_limit,
)
from app.junit_parser import JUnitParseError, ParsedTestCase, parse_junit


class InvalidArchive(ValueError):
    """The artifact cannot be read as a ZIP archive."""


def extract_junit_files(
    zip_bytes: bytes, max_member_bytes: int = 10_000_000, max_members: int = 50
) -> list[tuple[str, bytes]]:
    files = []
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
            for member in archive.infolist():
                if len(files) >= max_members:
                    break
                name = member.filename
                if member.is_dir() or not name.endswith(".xml"):
                    continue
                if PureWindowsPath(name).anchor or ".." in name:
                    continue
                if member.file_size > max_member_bytes:
                    continue
                with archive.open(member) as source:
                    data = source.read(max_member_bytes + 1)
                if len(data) <= max_member_bytes:
                    files.append((name, data))
    except (zipfile.BadZipFile, zlib.error, RuntimeError, OSError, ValueError, EOFError) as exc:
        raise InvalidArchive("Invalid or corrupt ZIP archive") from exc
    return files


def _store_result(db: Session, run: models.WorkflowRun, variant: str, case: ParsedTestCase) -> int:
    identity = {"repo_id": run.repo_id, "classname": case.classname, "name": case.name}
    db.execute(
        insert(models.TestCase)
        .values(**identity, file=case.file)
        .on_conflict_do_nothing(index_elements=["repo_id", "classname", "name"])
    )
    stored = db.scalars(select(models.TestCase).filter_by(**identity)).one()
    if not stored.file and case.file:
        stored.file = case.file

    fields = {
        "status": case.status,
        "duration_ms": case.duration_ms,
        "failure_type": case.failure_type,
        "failure_message": case.failure_message,
    }
    db.execute(
        insert(models.TestResult)
        .values(test_case_id=stored.id, run_id=run.id, variant=variant, **fields)
        .on_conflict_do_update(index_elements=["test_case_id", "run_id", "variant"], set_=fields)
    )
    return stored.id


def _process_artifact(
    db: Session,
    gh: GitHubClient,
    repo: models.Repository,
    run: models.WorkflowRun,
    item: dict,
    max_bytes: int,
) -> models.RunArtifact | None:
    db.execute(
        insert(models.RunArtifact)
        .values(run_id=run.id, github_artifact_id=item["id"], name=item["name"], status="pending")
        .on_conflict_do_nothing(index_elements=["github_artifact_id"])
    )
    artifact = db.scalars(
        select(models.RunArtifact).filter_by(github_artifact_id=item["id"]).with_for_update()
    ).one()
    if artifact.status == "ingested" or artifact.run_id != run.id:
        return None

    artifact.size_bytes = item.get("size_in_bytes")
    artifact.error = None
    artifact.tests_ingested = 0
    if item.get("expired"):
        artifact.status = "expired"
    elif artifact.size_bytes is not None and artifact.size_bytes > max_bytes:
        artifact.status = "skipped"
        artifact.error = f"Artifact exceeds {max_bytes} bytes"
    else:
        try:
            # Keep the tracking row outside the savepoint so a parse failure can be recorded.
            with db.begin_nested():
                check_rate_limit(gh)
                archive = gh.download_artifact_zip(repo.owner, repo.name, item["id"], max_bytes)
                files = extract_junit_files(archive)
                if not files:
                    artifact.status = "skipped"
                    artifact.error = "No eligible XML files"
                else:
                    case_ids = set()
                    for _, data in files:
                        for case in parse_junit(data):
                            case_ids.add(_store_result(db, run, artifact.name, case))
                    artifact.tests_ingested = len(case_ids)
                    artifact.status = "ingested"
        except ArtifactTooLarge as exc:
            artifact.status = "skipped"
            artifact.error = str(exc)
        except (InvalidArchive, JUnitParseError) as exc:
            artifact.status = "failed"
            artifact.error = str(exc)
        except (DataError, IntegrityError) as exc:
            artifact.status = "failed"
            artifact.error = f"Invalid test result data: {type(exc).__name__}"
    artifact.processed_at = func.now()
    return artifact


def ingest_run_tests(
    db: Session, gh: GitHubClient, repo: models.Repository, run: models.WorkflowRun
) -> dict[str, int]:
    summary = {
        "artifacts_found": 0,
        "artifacts_ingested": 0,
        "artifacts_skipped": 0,
        "tests_ingested": 0,
    }
    settings = get_settings()
    try:
        # Recheck after acquiring the lock in case another worker has just finished.
        db.refresh(run, with_for_update=True)
        if run.status != "completed" or run.tests_checked_at is not None:
            db.commit()
            return summary
        check_rate_limit(gh)
        items = gh.list_run_artifacts(repo.owner, repo.name, run.github_run_id)
        for item in items:
            if not fnmatch(item["name"], settings.ARTIFACT_NAME_PATTERN):
                continue
            summary["artifacts_found"] += 1
            artifact = _process_artifact(db, gh, repo, run, item, settings.ARTIFACT_MAX_BYTES)
            if artifact is not None and artifact.status == "ingested":
                summary["artifacts_ingested"] += 1
                summary["tests_ingested"] += artifact.tests_ingested
            else:
                summary["artifacts_skipped"] += 1
        run.tests_checked_at = func.now()
        db.commit()
    except Exception as exc:
        db.rollback()
        if (
            isinstance(exc, GitHubError)
            and exc.status_code in (403, 429)
            and gh.rate_limit_remaining == 0
        ):
            raise RateLimitLow.from_epoch(gh.rate_limit_reset) from exc
        raise
    return summary
