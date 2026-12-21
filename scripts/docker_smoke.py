"""Smoke test for the Docker Compose stack: python scripts/docker_smoke.py

Run it after `docker compose up -d --wait` (docs/docker.md; the CI "docker" job runs it). It needs
only the Python standard library and the docker CLI. Compose finds the project and env file
through the usual COMPOSE_* environment variables. Exit code 0 means every check passed.
"""

import argparse
import json
import re
import subprocess
import sys
import tarfile
import urllib.error
import urllib.request
from email.message import Message
from pathlib import PurePosixPath

CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'; "
    "object-src 'none'"
)
SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}
IMMUTABLE = "public, max-age=31536000, immutable"
NON_ROOT_SERVICES = ("api", "worker", "web")
IMAGES = ("testpulse-backend:local", "testpulse-web:local")

failures: list[str] = []


def check(ok: bool, message: str) -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {message}")
    if not ok:
        failures.append(message)


class Response:
    def __init__(self, status: int, headers: Message, body: bytes) -> None:
        self.status = status
        self.headers = headers
        self.body = body

    def header(self, name: str) -> str | None:
        return self.headers.get(name)

    def header_count(self, name: str) -> int:
        return len(self.headers.get_all(name) or [])


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


OPENER = urllib.request.build_opener(NoRedirect)


def fetch(url: str, *, method: str = "GET", data: bytes | None = None, headers=None) -> Response:
    if not url.startswith(("http://", "https://")):
        raise ValueError(f"not an http(s) URL: {url}")
    request = urllib.request.Request(url, data=data, method=method, headers=headers or {})  # noqa: S310 - scheme checked above
    try:
        with OPENER.open(request, timeout=15) as response:
            return Response(response.status, response.headers, response.read())
    except urllib.error.HTTPError as error:
        return Response(error.code, error.headers, error.read())


def check_security_headers(response: Response, where: str) -> None:
    for name, expected in SECURITY_HEADERS.items():
        value = response.header(name)
        count = response.header_count(name)
        check(
            value == expected and count == 1,
            f"{where}: {name} sent once with the expected value (got {count}x {value!r})",
        )


def check_web(base: str) -> None:
    index = fetch(f"{base}/")
    html = index.body.decode("utf-8", "replace")
    check(index.status == 200, f"GET / is 200 (got {index.status})")
    check(
        (index.header("Content-Type") or "").startswith("text/html") and '<div id="root">' in html,
        "GET / serves index.html",
    )
    check(index.header("Cache-Control") == "no-cache", "index.html is Cache-Control: no-cache")
    check(index.header("Server") == "nginx", f"no nginx version (Server: {index.header('Server')})")
    check_security_headers(index, "index.html")

    spa = fetch(f"{base}/repos/1/failures")
    check(
        spa.status == 200 and spa.body == index.body,
        f"SPA fallback: /repos/1/failures serves index.html (got {spa.status})",
    )

    assets = re.findall(r'(?:src|href)="(/assets/[^"]+\.js)"', html)
    check(bool(assets), "index.html references a hashed /assets/*.js file")
    if assets:
        asset = fetch(f"{base}{assets[0]}", headers={"Accept-Encoding": "gzip"})
        check(asset.status == 200, f"GET {assets[0]} is 200 (got {asset.status})")
        check(
            asset.header("Cache-Control") == IMMUTABLE,
            f"hashed asset cached 1 year, immutable (got {asset.header('Cache-Control')!r})",
        )
        check(asset.header("Content-Encoding") == "gzip", "hashed asset is gzip-compressed")
        check_security_headers(asset, "asset")

    missing = fetch(f"{base}/assets/does-not-exist.js")
    check(missing.status == 404, f"a missing asset is 404, not index.html (got {missing.status})")
    check_security_headers(missing, "404 response")


def check_api(base: str) -> None:
    health = fetch(f"{base}/api/health")
    check(health.status == 200, f"GET /api/health through nginx is 200 (got {health.status})")
    check(
        health.status == 200 and json.loads(health.body).get("status") == "ok",
        "/api/health says ok",
    )
    check_security_headers(health, "/api/health")

    ready = fetch(f"{base}/api/ready")
    body = json.loads(ready.body or b"{}")
    status = body.get("status")
    check(
        ready.status == 200 and status in ("ok", "degraded"),
        f"GET /api/ready is 200 and ok or degraded (got {ready.status}, {status!r})",
    )
    print(f"      readiness checks: {json.dumps(body.get('checks'), sort_keys=True)}")

    big = b"x" * 1_500_000  # over nginx's 1m default, under the webhook's 25m
    login = fetch(f"{base}/api/auth/login", method="POST", data=big)
    check(login.status == 413, f"a 1.5 MB body to /api/auth/login is 413 (got {login.status})")
    webhook = fetch(f"{base}/api/webhooks/github", method="POST", data=big)
    # Reaching the API is enough: it answers in JSON (401 bad signature, or 503 when
    # WEBHOOK_SECRET is unset, as in CI); nginx itself would answer 413 or 502 in HTML.
    check(
        webhook.status != 413
        and (webhook.header("Content-Type") or "").startswith("application/json"),
        f"a 1.5 MB webhook delivery passes nginx to the API (got {webhook.status})",
    )


def docker(*args: str) -> subprocess.CompletedProcess[str]:
    """The docker CLI from PATH, with arguments chosen by this script (no shell)."""
    return subprocess.run(  # noqa: S603
        ["docker", *args],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )


def check_non_root() -> None:
    for service in NON_ROOT_SERVICES:
        result = docker("compose", "exec", "-T", service, "id", "-u")
        uid = result.stdout.strip()
        check(
            result.returncode == 0 and uid.isdigit() and uid != "0",
            f"{service} runs as a non-root user (uid {uid or result.stderr.strip()})",
        )


def env_files_in_image(image: str) -> list[str]:
    """Every file in the image's filesystem whose name starts with ".env"."""
    created = docker("create", image)
    if created.returncode != 0:
        raise RuntimeError(f"docker create {image} failed: {created.stderr.strip()}")
    container = created.stdout.strip()
    try:
        export_command = ["docker", "export", container]  # the docker CLI, no shell
        with (
            subprocess.Popen(export_command, stdout=subprocess.PIPE) as export,  # noqa: S603
            tarfile.open(fileobj=export.stdout, mode="r|") as archive,
        ):
            return [
                member.name
                for member in archive
                if PurePosixPath(member.name).name.startswith(".env")
            ]
    finally:
        docker("rm", container)


def check_images(images: tuple[str, ...]) -> None:
    for image in images:
        found = env_files_in_image(image)
        check(not found, f"{image} contains no .env file ({', '.join(found) or 'none found'})")
    sizes = docker("image", "ls", "--format", "{{.Repository}}:{{.Tag}}  {{.Size}}", "testpulse-*")
    print("Image sizes:\n" + sizes.stdout.rstrip())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--web-url", default="http://127.0.0.1:8090", help="the web service")
    parser.add_argument("--images", nargs="*", default=list(IMAGES), help="images to inspect")
    args = parser.parse_args()
    base = args.web_url.rstrip("/")
    check_web(base)
    check_api(base)
    check_non_root()
    check_images(tuple(args.images))
    if failures:
        print(f"\n{len(failures)} check(s) failed.", file=sys.stderr)
        return 1
    print("\nAll Docker smoke checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
