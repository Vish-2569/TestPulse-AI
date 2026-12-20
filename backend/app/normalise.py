"""Normalise failure text into stable signatures. Pure functions only."""

import re

_TIMESTAMP = re.compile(
    r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?"
)
_UUID = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_ADDRESS = re.compile(r"\b0x[0-9a-fA-F]{6,}\b")
_SHA = re.compile(r"\b(?:[0-9a-fA-F]{64}|[0-9a-fA-F]{40})\b")
# A drive path, or a relative path that ends in a file extension such as tests\test_x.py.
# Other backslashes, like "\n" inside an assertion message, are left alone.
_BACKSLASH_PATH = re.compile(r"(?:\b[A-Za-z]:\\|\b[\w.\-]+\\)[^\s\"'<>|:*?]*")
_RUNNER_WORKSPACE = re.compile(r"(?:/home/runner|/Users/runner)/work/([^/\s]+)/\1/")
_TOOLCACHE_PYTHON = re.compile(r"/opt/hostedtoolcache/Python/[^/\s]+/x64")
# Up to the first folder that commonly starts repository code.
_WINDOWS_PREFIX = re.compile(r"\b[A-Za-z]:/(?:[^/\s:\"'<>|]+/)*?(?=(?:tests|test|src|app|lib)/)")
# Not part of an identifier (test_x1, py3, sha256), a version (3.12.16) or a unit (2.0s).
_NUMBER = re.compile(r"(?<![\w.\-])-?\d+(?:\.\d+)?(?!\w)(?!\.\d)")

_EXCEPTION = re.compile(
    r"^(?:[A-Za-z_]\w*\.)*"
    r"(?:(?:[A-Za-z_]\w*)?(?:Error|Exception|Warning|Failure)|Failed|KeyboardInterrupt|SystemExit)"
    r"(?::.*)?$"
)
_PYTEST_LOCATION = re.compile(r"^\S+\.py:(?:\d+|<N>): .+$")
_PYTHON_FRAME = re.compile(r'^File "[^"]+", line (?:\d+|<N>)(?:, in .+)?$')
_FRAMEWORK_MARKERS = (
    "site-packages",
    "dist-packages",
    "<PYTHON>",
    "/usr/lib",
    "/usr/local/lib",
    "<frozen",
)
_PROGRESS = re.compile(r"\b(?:PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)\s*\[\s*\d+%\]")
_NOISE = ("Process completed with exit code", "short test summary info", "generated xml file")
_FALLBACK_LINES = 20
# Location and frame lines, e.g. "tests/x.py:<N>: Failed" or 'File "x.py", line <N>, in f'.
_LOCATION_LINE = re.compile(r'^(?:\S+\.py:(?:\d+|<N>):|File "[^"]+", line )')


def is_location_line(line: str) -> bool:
    """True for a pytest location line or a Python traceback frame line."""
    return _LOCATION_LINE.match(line) is not None


def _forward_slashes(match: re.Match[str]) -> str:
    token = match.group(0)
    # Mixed separators mean an escaped string such as "\/home\/runner", not a Windows path.
    if "/" in token:
        return token
    if token[1:3] == ":\\" or re.search(r"\.[A-Za-z]\w*$", token):
        return token.replace("\\", "/")
    return token


def normalise_line(line: str) -> str:
    """Replace volatile details (times, ids, addresses, paths, numbers) with placeholders."""
    if "-" in line and ":" in line:
        line = _TIMESTAMP.sub("<TS>", line)
    if "-" in line:
        line = _UUID.sub("<UUID>", line)
    if "0x" in line:
        line = _ADDRESS.sub("<ADDR>", line)
    line = _SHA.sub("<SHA>", line)
    if "\\" in line:
        line = _BACKSLASH_PATH.sub(_forward_slashes, line)
    if "/work/" in line:
        line = _RUNNER_WORKSPACE.sub("", line)
    if "hostedtoolcache" in line:
        line = _TOOLCACHE_PYTHON.sub("<PYTHON>", line)
    if ":/" in line:
        line = _WINDOWS_PREFIX.sub("", line)
    line = _NUMBER.sub("<N>", line)
    return " ".join(line.split())


def _is_noise(line: str) -> bool:
    return any(marker in line for marker in _NOISE) or _PROGRESS.search(line) is not None


def _cap(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    # Prefer whole lines; only a first line longer than the cap is cut mid-line.
    if "\n" in cut:
        cut = cut[: cut.rfind("\n")]
    return cut.rstrip()


def build_signature(text: str, max_frames: int = 3, max_chars: int = 2000) -> str:
    """Reduce a failure message or log excerpt to the lines that identify the failure.

    Keeps pytest E lines, exception lines and up to max_frames of the repository's own
    frames (the ones nearest the failure), normalised and de-duplicated in order.
    """
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return ""
    # Text that is already fully normalised, such as an existing signature, is kept as is.
    # This makes build_signature idempotent even though it strips the "E" prefix.
    if all(normalise_line(line) == line for line in lines):
        return _cap("\n".join(lines), max_chars)

    kept: list[tuple[str, bool]] = []
    seen: set[str] = set()
    for line in lines:
        if _is_noise(line):
            continue
        is_frame = False
        if line.startswith(("E ", "E\t")):
            candidate = line[1:].strip()
        elif _EXCEPTION.match(line):
            candidate = line
        elif _PYTEST_LOCATION.match(line) or _PYTHON_FRAME.match(line):
            candidate, is_frame = line, True
        else:
            continue
        normalised = normalise_line(candidate)
        if not normalised or normalised in seen:
            continue
        if is_frame and any(marker in normalised for marker in _FRAMEWORK_MARKERS):
            continue
        seen.add(normalised)
        kept.append((normalised, is_frame))

    if kept:
        frames = [index for index, (_, is_frame) in enumerate(kept) if is_frame]
        dropped = set(frames[: max(len(frames) - max_frames, 0)])
        selected = [line for index, (line, _) in enumerate(kept) if index not in dropped]
    else:
        normalised_lines = [normalise_line(line) for line in lines if not _is_noise(line)]
        selected = [line for line in normalised_lines if line][-_FALLBACK_LINES:]
    return _cap("\n".join(selected), max_chars)
