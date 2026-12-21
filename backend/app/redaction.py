"""Redact credentials from log text. Pure functions only."""

import re
from bisect import bisect_right
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace
from itertools import accumulate

from app.log_excerpt import Excerpt

MASKED = "***"
_PRIVATE_KEY_LINE = "[REDACTED:private_key]"
_KEY_BEGIN = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
_KEY_END = re.compile(r"-----END [A-Z0-9 ]*PRIVATE KEY-----")
# Names of keys whose values get redacted (a regex alternation), not a credential.
_SECRET_KEYS = (
    "password|passwd|pwd|secret|token|api_key|apikey|access_token|client_secret|private_key"  # noqa: S105
)
_IGNORED_VALUES = {"", "null", "none", "true", "false"}
_SECRET_WORDS = ("password", "passwd", "pwd", "secret", "token", "apikey", "api_key", "private_key")
_SECRET_SEPARATOR = re.compile(r"""["']?\s*[:=]""")
# Hints start with a literal so the regex engine can jump straight to candidates.
_URL_HINT = re.compile(r"://[^\s/@:\[\]]*:[^\s/@]+@")
_EMAIL_HINT = re.compile(r"@[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}")
# Lowercase literals of which each rule needs at least one; used to find candidate lines.
_PLAIN_TRIGGERS = (
    "ghp_",
    "gho_",
    "ghu_",
    "ghs_",
    "ghr_",
    "github_pat_",
    "akia",
    "asia",
    "aiza",
    "xox",
    "eyj",
    "authorization",
    "bearer",
)


@dataclass
class RedactionResult:
    text: str
    counts: dict[str, int]


@dataclass(frozen=True)
class _Rule:
    label: str
    pattern: re.Pattern[str]
    # Cheap test on the lowercased line that must pass before the full pattern runs. Each
    # check is a necessary condition of its pattern, so it only saves time.
    check: Callable[[str], bool]
    # Returns the replacement, or None to leave the match unchanged.
    replace: Callable[[re.Match[str], str], str | None]


def _has_secret_key(low: str) -> bool:
    """True if a secret keyword is followed by an optional quote and ':' or '='."""
    for word in _SECRET_WORDS:
        start = low.find(word)
        while start != -1:
            if _SECRET_SEPARATOR.match(low, start + len(word)):
                return True
            start = low.find(word, start + 1)
    return False


def _whole(match: re.Match[str], marker: str) -> str:
    return marker


def _keep_prefix(match: re.Match[str], marker: str) -> str:
    return match.group("keep") + marker


def _url(match: re.Match[str], marker: str) -> str | None:
    if match.group("password").startswith(MASKED):
        return None
    return f"{match.group('scheme')}{marker}@"


def _secret(match: re.Match[str], marker: str) -> str | None:
    value = match.group("value")
    quote = value[0] if value[:1] in ("'", '"') else ""
    inner = value[1:-1] if quote else value
    key = match.group("key").strip("'\"").lower()
    if (
        inner.lower() in _IGNORED_VALUES
        or inner.startswith((MASKED, "[REDACTED:", "$"))
        # In shells PWD is the working directory, not a password.
        or (key.endswith("pwd") and inner.startswith(("/", "~")))
    ):
        return None
    return f"{match.group('key')}{match.group('sep')}{quote}{marker}{quote}"


_RULES = (
    _Rule(
        "url_credentials",
        re.compile(r"(?P<scheme>[A-Za-z][A-Za-z0-9+.-]*://)[^\s/@:\[\]]*:(?P<password>[^\s/@]+)@"),
        lambda low: "://" in low and _URL_HINT.search(low) is not None,
        _url,
    ),
    _Rule(
        "github_token",
        re.compile(r"(?<![A-Za-z0-9_])(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,})"),
        lambda low: "gh" in low or "github_pat_" in low,
        _whole,
    ),
    _Rule(
        "aws_key",
        re.compile(r"(?<![A-Za-z0-9])(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Za-z0-9])"),
        lambda low: "akia" in low or "asia" in low,
        _whole,
    ),
    _Rule(
        "google_key",
        re.compile(r"(?<![A-Za-z0-9_-])AIza[0-9A-Za-z_-]{35}(?![0-9A-Za-z_-])"),
        lambda low: "aiza" in low,
        _whole,
    ),
    _Rule(
        "slack_token",
        re.compile(r"(?<![A-Za-z0-9])xox[abprs]-[A-Za-z0-9-]{10,}"),
        lambda low: "xox" in low,
        _whole,
    ),
    _Rule(
        "jwt",
        re.compile(r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}"),
        lambda low: "eyj" in low,
        _whole,
    ),
    _Rule(
        "basic_auth",
        re.compile(
            r"(?i)(?P<keep>\bauthorization:\s*basic\s+)[A-Za-z0-9+/]{4,}={0,2}(?![A-Za-z0-9+/=])"
        ),
        lambda low: "authorization" in low,
        _keep_prefix,
    ),
    _Rule(
        "bearer",
        # Require a digit so prose such as "a Bearer token" is left alone.
        re.compile(r"(?i)(?P<keep>\bbearer\s+)(?=[A-Za-z0-9._~+/-]*\d)[A-Za-z0-9._~+/-]{8,}=*"),
        lambda low: "bearer" in low,
        _keep_prefix,
    ),
    _Rule(
        "secret",
        re.compile(
            rf"""(?ix)
            (?P<key>(?<![A-Za-z0-9])["']?(?:[A-Za-z0-9]+[_-])*(?:{_SECRET_KEYS})["']?)
            (?P<sep>\s*[:=]\s*)
            (?P<value>"[^"]*"|'[^']*'|[^\s"',;&]+)
            """
        ),
        lambda low: (":" in low or "=" in low) and _has_secret_key(low),
        _secret,
    ),
    _Rule(
        "email",
        re.compile(
            r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*"
            r"\.[A-Za-z]{2,}(?![A-Za-z0-9-])"
        ),
        lambda low: "@" in low and _EMAIL_HINT.search(low) is not None,
        _whole,
    ),
)


def _redact_line(line: str, counts: Counter) -> str:
    low = line.lower()
    for rule in _RULES:
        if not rule.check(low):
            continue
        marker = f"[REDACTED:{rule.label}]"

        def substitute(match: re.Match[str], rule: _Rule = rule, marker: str = marker) -> str:
            replacement = rule.replace(match, marker)
            if replacement is None:
                return match.group(0)
            counts[rule.label] += 1
            return replacement

        updated = rule.pattern.sub(substitute, line)
        if updated != line:
            line, low = updated, updated.lower()
    return line


def redact_lines(lines: list[str]) -> tuple[list[str], dict[str, int]]:
    """Redact each line, keeping the same number of lines.

    Each line of a private key block becomes a marker; the count is one per block.
    """
    counts: Counter = Counter()
    output = list(lines)
    candidates, key_lines = _candidate_lines(lines)

    in_blocks: set[int] = set()
    for index in key_lines:
        if index in in_blocks or not _KEY_BEGIN.search(lines[index]):
            continue
        counts["private_key"] += 1
        # A missing END line redacts everything after BEGIN, failing safe.
        end = index
        while end < len(lines) - 1 and not _KEY_END.search(lines[end]):
            end += 1
        for block_index in range(index, end + 1):
            output[block_index] = _PRIVATE_KEY_LINE
            in_blocks.add(block_index)

    for index in candidates:
        if index not in in_blocks:
            output[index] = _redact_line(lines[index], counts)
    return output, dict(counts)


def _candidate_lines(lines: list[str]) -> tuple[list[int], list[int]]:
    """Return sorted indexes of lines that may need redacting, and of possible key headers.

    The joined text is scanned with str.find, so lines without any trigger cost no Python
    work. Every trigger is a necessary condition of its rule, so no match is ever missed.
    """
    lowered = [line.lower() for line in lines]
    text = "\n".join(lowered)
    starts = list(accumulate((len(line) + 1 for line in lowered), initial=0))
    candidates: set[int] = set()
    key_lines: set[int] = set()

    def scan(literal: str, found: set[int], verify: Callable[[int], bool] | None = None) -> None:
        position = text.find(literal)
        while position != -1:
            index = bisect_right(starts, position) - 1
            if verify is None or verify(position):
                found.add(index)
                # One hit marks the line; continue from the next line.
                position = starts[index + 1]
            else:
                position += 1
            position = text.find(literal, position)

    for literal in _PLAIN_TRIGGERS:
        scan(literal, candidates)
    scan("://", candidates, lambda position: _URL_HINT.match(text, position) is not None)
    scan("@", candidates, lambda position: _EMAIL_HINT.match(text, position) is not None)

    def separator_after(size: int) -> Callable[[int], bool]:
        return lambda position: _SECRET_SEPARATOR.match(text, position + size) is not None

    for word in _SECRET_WORDS:
        scan(word, candidates, separator_after(len(word)))
    scan("private key", key_lines)
    return sorted(candidates), sorted(key_lines)


def redact(text: str) -> RedactionResult:
    lines, counts = redact_lines(text.split("\n"))
    return RedactionResult("\n".join(lines), counts)


def redact_excerpt(excerpt: Excerpt) -> tuple[Excerpt, dict[str, int]]:
    texts, counts = redact_lines([text for _, text in excerpt.lines])
    lines = [(number, text) for (number, _), text in zip(excerpt.lines, texts, strict=True)]
    return replace(excerpt, lines=lines), counts
