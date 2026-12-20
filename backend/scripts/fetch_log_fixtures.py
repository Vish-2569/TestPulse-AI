"""Fetch TestPulse demo logs with `python -m scripts.fetch_log_fixtures`."""

import json
import logging
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import httpx

from app.config import get_settings

ACTIONS = "/repos/Vish-2569/testpulse-demo/actions"
OUTPUT = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "logs"
MAX_BYTES = 5_000_000
SECRET_MARKERS = (b"ghp_", b"github_pat_", b"AKIA")


@dataclass(frozen=True)
class Target:
    filename: str
    branch: str
    status: str
    job_name: str | None = "tests (3.12)"
    marker: bytes | None = None


TARGETS = (
    Target("flaky_main.log", "main", "failure", None, b"Simulated inventory sync timeout"),
    Target("timeout.log", "scenario/timeout", "failure"),
    Target("missing_dependency.log", "scenario/missing-dependency", "failure"),
    Target("assertion_bug.log", "scenario/assertion-bug", "failure"),
    Target("success_main.log", "main", "success"),
)


def newest_run(client: httpx.Client, target: Target) -> int | None:
    params = {"branch": target.branch, "status": target.status, "per_page": 20}
    response = client.get(f"{ACTIONS}/runs", params=params)
    response.raise_for_status()
    runs = response.json()["workflow_runs"]
    if not runs:
        return None
    return max(runs, key=lambda run: (run["created_at"], run["id"]))["id"]


def list_jobs(client: httpx.Client, run_id: int) -> Iterator[dict]:
    page = 1
    while True:
        response = client.get(
            f"{ACTIONS}/runs/{run_id}/jobs", params={"per_page": 100, "page": page}
        )
        response.raise_for_status()
        data = response.json()
        yield from data["jobs"]
        if not data["jobs"] or page * 100 >= data.get("total_count", 0):
            return
        page += 1


def download_log(client: httpx.Client, job_id: int) -> bytes | None:
    with client.stream("GET", f"{ACTIONS}/jobs/{job_id}/logs") as response:
        response.raise_for_status()
        length = response.headers.get("content-length", "")
        if length.isdecimal() and int(length) > MAX_BYTES:
            return None
        body = bytearray()
        for chunk in response.iter_bytes(chunk_size=64 * 1024):
            if len(body) + len(chunk) > MAX_BYTES:
                return None
            body.extend(chunk)
        return bytes(body)


def error_label(exc: Exception) -> str:
    # Never print raw exceptions: they can contain a signed download URL.
    if isinstance(exc, httpx.HTTPStatusError):
        if exc.response.status_code == 410:
            return "log expired (HTTP 410)"
        return f"HTTP {exc.response.status_code}"
    return type(exc).__name__


def fetch(client: httpx.Client, target: Target, token: str) -> tuple[dict, int] | None:
    run_id = newest_run(client, target)
    if run_id is None:
        print(f"{target.filename}: no {target.status} run on {target.branch}")
        return None

    for job in list_jobs(client, run_id):
        if target.job_name is not None and job["name"] != target.job_name:
            continue
        if target.filename in ("flaky_main.log", "timeout.log") and job["conclusion"] != "failure":
            continue
        job_id = job["id"]
        try:
            body = download_log(client, job_id)
        except httpx.HTTPError as exc:
            print(f"{target.filename}: job {job_id}: {error_label(exc)}")
            continue
        if body is None:
            print(f"{target.filename}: job {job_id} exceeds 5 MB; skipping")
            continue

        failed_step = next(
            (step["name"] for step in job.get("steps", []) if step.get("conclusion") == "failure"),
            None,
        )
        metadata = {
            "run_id": run_id,
            "job_id": job_id,
            "job_name": job["name"],
            "failed_step": failed_step,
        }
        labels = f"{job['name']}\n{failed_step}".encode()
        if any(marker in body or marker in labels for marker in (*SECRET_MARKERS, token.encode())):
            print(f"WARNING: {target.filename}: possible credential in job {job_id}; not saved")
            continue
        if target.marker is not None and target.marker not in body:
            continue

        (OUTPUT / target.filename).write_bytes(body)
        return metadata, len(body)

    print(f"{target.filename}: no usable matching job log in run {run_id}")
    return None


def main() -> None:
    settings = get_settings()
    token = settings.GITHUB_TOKEN
    if not token:
        raise SystemExit("Set GITHUB_TOKEN with Actions read access first.")
    api = httpx.URL(settings.GITHUB_API_URL)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)

    def authorize_api_only(request: httpx.Request) -> None:
        # httpx runs this hook on every hop, including the log-storage redirect.
        request.headers.pop("Authorization", None)
        url = request.url
        if (url.scheme, url.host, url.port) == (api.scheme, api.host, api.port):
            request.headers["Authorization"] = f"Bearer {token}"

    index = {}
    summaries = []
    with httpx.Client(
        base_url=api,
        follow_redirects=True,
        event_hooks={"request": [authorize_api_only]},
        headers={
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "TestPulse",
        },
        timeout=30.0,
    ) as client:
        for target in TARGETS:
            try:
                result = fetch(client, target, token)
            except (httpx.HTTPError, OSError, KeyError, TypeError, ValueError) as exc:
                print(f"{target.filename}: {error_label(exc)}")
                result = None
            if result is None:
                summaries.append(f"{target.filename}: NOT FOUND")
                continue
            metadata, size = result
            index[target.filename] = metadata
            summaries.append(
                f"{target.filename}: run={metadata['run_id']} job={metadata['job_name']} "
                f"failed_step={metadata['failed_step'] or '-'} size={size} bytes"
            )

    (OUTPUT / "index.json").write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")
    print("\n".join(summaries))


if __name__ == "__main__":
    main()
