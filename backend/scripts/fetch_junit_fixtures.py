"""Download real JUnit fixtures with `python -m scripts.fetch_junit_fixtures`."""

import io
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path

import httpx

from app.config import get_settings

ACTIONS = "/repos/Vish-2569/testpulse-demo/actions"
OUTPUT = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "junit"
MAX_ZIP = 20_000_000
MAX_XML = 10_000_000
PY311 = "test-results-py3.11"
PY312 = "test-results-py3.12"


@dataclass(frozen=True)
class Target:
    filename: str
    branch: str
    conclusion: str
    artifacts: tuple[str, ...] = (PY312,)
    marker: bytes | None = None


TARGETS = (
    Target("main_all_passed.xml", "main", "success"),
    Target(
        "main_flaky_failed.xml",
        "main",
        "failure",
        (PY311, PY312),
        b"Simulated inventory sync timeout",
    ),
    Target("timeout.xml", "scenario/timeout", "failure"),
    Target("missing_dependency.xml", "scenario/missing-dependency", "failure"),
    Target("assertion_bug.xml", "scenario/assertion-bug", "failure"),
)


class SkipArtifact(Exception):
    """An artifact is unusable; keep searching older runs."""


def download_xml(client: httpx.Client, artifact: dict) -> bytes:
    if artifact.get("size_in_bytes", 0) > MAX_ZIP:
        raise SkipArtifact("ZIP exceeds 20 MB")
    archive = io.BytesIO()
    with client.stream("GET", f"{ACTIONS}/artifacts/{artifact['id']}/zip") as response:
        response.raise_for_status()
        if int(response.headers.get("content-length", 0)) > MAX_ZIP:
            raise SkipArtifact("ZIP exceeds 20 MB")
        for chunk in response.iter_bytes(chunk_size=64 * 1024):
            if archive.tell() + len(chunk) > MAX_ZIP:
                raise SkipArtifact("ZIP exceeds 20 MB")
            archive.write(chunk)

    with zipfile.ZipFile(archive) as zipped:
        try:
            member = zipped.getinfo("junit.xml")
        except KeyError as exc:
            raise SkipArtifact("missing root-level junit.xml") from exc
        if member.file_size > MAX_XML:
            raise SkipArtifact("junit.xml exceeds 10 MB")
        with zipped.open(member) as source:
            xml = source.read(MAX_XML + 1)
        if len(xml) > MAX_XML:
            raise SkipArtifact("junit.xml exceeds 10 MB")
        return xml


def error_label(exc: Exception) -> str:
    # Do not log request headers, signed redirect URLs, or raw HTTP errors.
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    if isinstance(exc, SkipArtifact):
        return str(exc)
    return type(exc).__name__


def fetch(client: httpx.Client, target: Target) -> str:
    params = {"branch": target.branch, "status": target.conclusion, "per_page": 20}
    response = client.get(f"{ACTIONS}/runs", params=params)
    response.raise_for_status()
    runs = response.json()["workflow_runs"][:20]
    runs.sort(key=lambda run: (run["created_at"], run["id"]), reverse=True)

    for run in runs:
        run_id = run["id"]
        try:
            response = client.get(f"{ACTIONS}/runs/{run_id}/artifacts", params={"per_page": 100})
            response.raise_for_status()
            artifacts = response.json()["artifacts"]
        except httpx.HTTPError as exc:
            print(f"{target.filename}: cannot list artifacts for run {run_id}: {error_label(exc)}")
            continue

        for name in target.artifacts:
            for artifact in artifacts:
                if artifact["name"] != name or artifact.get("expired"):
                    continue
                try:
                    xml = download_xml(client, artifact)
                except (
                    SkipArtifact,
                    httpx.HTTPError,
                    zipfile.BadZipFile,
                    zlib.error,
                    RuntimeError,
                    EOFError,
                    OSError,
                    ValueError,
                ) as exc:
                    print(f"{target.filename}: skipping run {run_id}, {name}: {error_label(exc)}")
                    continue
                if target.marker is not None and target.marker not in xml:
                    continue
                (OUTPUT / target.filename).write_bytes(xml)
                return f"run={run_id} branch={target.branch} artifact={name} size={len(xml)} bytes"

    print(f"{target.filename}: no matching usable report in {len(runs)} {target.branch} runs")
    return "NOT FOUND"


def main() -> None:
    settings = get_settings()
    if not settings.GITHUB_TOKEN:
        raise SystemExit("Set GITHUB_TOKEN with Actions read access before downloading fixtures.")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    headers = {
        "Authorization": f"Bearer {settings.GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "TestPulse",
    }
    summaries = []
    with httpx.Client(
        base_url=settings.GITHUB_API_URL, headers=headers, follow_redirects=True, timeout=30.0
    ) as client:
        for target in TARGETS:
            try:
                result = fetch(client, target)
            except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError) as exc:
                print(f"{target.filename}: download or save failed: {error_label(exc)}")
                result = "NOT FOUND"
            summaries.append(f"{target.filename}: {result}")
    print("\n".join(summaries))


if __name__ == "__main__":
    main()
