"""Deterministic, rule-based failure categories: always stored, and the fallback for AI.

Matching is pure text work (no network, no database). The group's own error message is
checked first, in priority order; only when it matches no rule is every excerpt line
checked, again in priority order. This keeps a second, unrelated failure printed in the
same job log from overriding the group's own error. Recorded flaky history beats text.
"""

import re
from dataclasses import dataclass

from app.ai.prompt import ExcerptLine, FailureContext
from app.ai.schema import Category
from app.redaction import redact

RULES_VERSION = "r1"
RULES_MODEL = "rules"
MAX_EVIDENCE = 10
_MESSAGE_LIMIT = 160
# Real error markers only: test names such as test_raises_value_error must not count.
_ERROR_MARKER = re.compile(
    r"\b[A-Z]\w*(?:Error|Exception)\b|\b(?:FAILED|ERROR)\b|\bFailed:|\bTraceback\b"
    r"|^E\s{3}|##\[error\]|(?i:\btimed out\b)"
)
_REGISTRY = (
    r"(?:registry|pypi\.org|pythonhosted\.org|npmjs\.(?:org|com)|yarnpkg\.com"
    r"|docker\.io|ghcr\.io|crates\.io|rubygems\.org|maven)"
)
_CONNECTION_ERROR = r"(?:ECONNRESET|ConnectionError|ConnectionResetError|Connection reset by peer)"


@dataclass(frozen=True)
class Rule:
    rule_id: str
    category: Category
    patterns: tuple[re.Pattern[str], ...]
    summary: str
    next_step: str
    # Matched from recorded pass/fail history instead of from text.
    needs_flaky_history: bool = False

    def matches(self, text: str) -> bool:
        return any(pattern.search(text) for pattern in self.patterns)


def _compile(*patterns: str) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(pattern) for pattern in patterns)


# Priority order: the first rule that matches wins.
RULES: tuple[Rule, ...] = (
    Rule(
        rule_id="flaky_history",
        category="suspected_flaky",
        patterns=(_ERROR_MARKER,),
        summary="{subject} is flaky by its pass/fail history; latest error: {message}",
        next_step=(
            "Check the test's recent pass/fail history and stabilise or quarantine it "
            "before treating this failure as a regression."
        ),
        needs_flaky_history=True,
    ),
    Rule(
        rule_id="infrastructure",
        category="infrastructure",
        patterns=_compile(
            r"lost communication with the server",
            r"The runner has received a shutdown signal",
            r"The operation was canceled",
            r"No space left on device",
            r"\bexit code 137\b",
            r"\bKilled\b",
            r"Could not resolve host",
            rf"(?i)\b{_CONNECTION_ERROR}\b.*{_REGISTRY}",
            rf"(?i){_REGISTRY}.*\b{_CONNECTION_ERROR}\b",
        ),
        summary="{subject} failed because the CI runner or network failed: {message}",
        next_step=(
            "Re-run the job; if it fails again, check runner memory, disk space and "
            "network access to package registries."
        ),
    ),
    Rule(
        rule_id="dependency",
        category="dependency",
        patterns=_compile(
            r"\bModuleNotFoundError\b",
            r"\bImportError\b",
            r"No matching distribution found",
            r"Could not find a version that satisfies",
            r"Cannot find module",
            r"npm (?:ERR!|error) (?:code E)?404\b",
        ),
        summary="{subject} failed because a dependency is missing or incompatible: {message}",
        next_step=(
            "Add or pin the missing package in the project's dependency list, then "
            "reinstall and re-run."
        ),
    ),
    Rule(
        rule_id="build_or_compile",
        category="build_or_compile",
        patterns=_compile(
            r"\bSyntaxError\b",
            r"\berror TS\d+",
            r"(?i)\bcompilation failed\b",
            r"(?i)\bfailed to compile\b",
            r"(?i)\bbuild failed\b",
            r"\bundefined reference to\b",
            r"(?i)\blinker command failed\b",
            r"\bcollect2: error\b",
            r"\bld: (?:cannot find|library not found)",
        ),
        summary="{subject} failed to build or compile: {message}",
        next_step="Fix the compile or build error in the cited lines and rebuild locally.",
    ),
    Rule(
        rule_id="configuration",
        category="configuration",
        patterns=_compile(
            r"(?i)\benvironment variable\b.{0,80}?\bnot set\b",
            r"\bKeyError: '[A-Z][A-Z0-9_]+'",
            r"Permission denied",
            r"Bad credentials",
            r"(?i)\b(?:HTTP(?:Error)?|status(?: code)?)\W{0,3}40[13]\b",
            r"\b40[13] (?:Client Error: )?(?:Unauthorized|Forbidden)\b",
        ),
        summary="{subject} failed because a setting, secret or permission is wrong: {message}",
        next_step=(
            "Check that the environment variables, secrets and permissions this workflow "
            "needs are set and valid."
        ),
    ),
    Rule(
        rule_id="timeout",
        category="timeout",
        patterns=_compile(
            # Not "pytest.mark.timeout(" or a "timeout-2.4.0" plugin version.
            r"(?i)(?<![\w.-])timeout(?:error|exception)?\b(?![-.]\d)",
            r"\bpytest-timeout\b(?!-\d)",
            r"(?i)\btimed out\b",
            r"exceeded the maximum execution time",
        ),
        summary="{subject} exceeded a time limit: {message}",
        next_step=(
            "Find the slow operation in the cited lines; fix it, or raise the limit if the "
            "work is expected to take longer."
        ),
    ),
    Rule(
        rule_id="test_assertion",
        category="test_assertion",
        patterns=_compile(
            r"\bAssertionError\b",
            r"(?:^|\bE\s+)assert\b",
            r"\bexpect\(.*\)\.(?:not\.)?to(?:Be|Equal|StrictEqual)\b",
        ),
        summary="{subject} failed an assertion: {message}",
        next_step="Compare the expected and actual values in the cited lines; fix the code or the test.",
    ),
)
UNKNOWN = Rule(
    rule_id="unknown",
    category="unknown",
    patterns=(),
    summary="No rule recognised the failure of {subject}: {message}",
    next_step="Read the excerpt; this failure needs manual triage.",
)


@dataclass(frozen=True)
class RuleResult:
    category: Category
    rule_id: str
    summary: str
    next_step: str
    evidence_lines: list[int]
    evidence_text: dict[int, str]

    @property
    def status(self) -> str:
        """Verified only when a real rule matched and cited at least one excerpt line."""
        return "verified" if self.rule_id != UNKNOWN.rule_id and self.evidence_lines else "weak"


def _single_line(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _evidence(rule: Rule, excerpt: list[ExcerptLine]) -> dict[int, str]:
    found: dict[int, str] = {}
    for line in excerpt:
        if line.number not in found and rule.matches(line.text):
            found[line.number] = redact(line.text).text
            if len(found) == MAX_EVIDENCE:
                break
    return found


def _winner(ctx: FailureContext) -> Rule:
    if ctx.flaky_state == "flaky":
        return RULES[0]
    text_rules = [rule for rule in RULES if not rule.needs_flaky_history]
    message = ctx.error_message or ""
    for rule in text_rules:
        if message and rule.matches(message):
            return rule
    for rule in text_rules:
        if any(rule.matches(line.text) for line in ctx.excerpt):
            return rule
    return UNKNOWN


def categorise(ctx: FailureContext) -> RuleResult:
    rule = _winner(ctx)
    evidence = _evidence(rule, ctx.excerpt)
    subject = ctx.test_name or (f"job {ctx.job}" if ctx.job else "this failure")
    message = ctx.error_message or next(iter(evidence.values()), None)
    if not message:
        message = next((line.text for line in ctx.excerpt if line.text.strip()), "no error message")
    fields = {
        "subject": _single_line(redact(subject).text, _MESSAGE_LIMIT),
        "message": _single_line(redact(message).text, _MESSAGE_LIMIT),
    }
    return RuleResult(
        category=rule.category,
        rule_id=rule.rule_id,
        summary=rule.summary.format(**fields),
        next_step=rule.next_step.format(**fields),
        evidence_lines=list(evidence),
        evidence_text=evidence,
    )
