"""Deterministic rules categoriser: pure functions, no network and no database."""

import copy
import json
from pathlib import Path

import pytest

from app.ai.prompt import ExcerptLine, FailureContext
from app.ai.rules import MAX_EVIDENCE, RULES, RULES_VERSION, UNKNOWN, categorise
from app.ai.validate import _REFERENCE
from app.log_excerpt import clean_log, extract_failure_excerpt
from app.redaction import redact_excerpt

LOGS = Path(__file__).parent / "fixtures" / "logs"
RULES_BY_ID = {rule.rule_id: rule for rule in (*RULES, UNKNOWN)}


def context(
    lines: list[str] | list[ExcerptLine],
    *,
    message: str | None = None,
    flaky_state: str | None = None,
    test_name: str | None = "tests.test_shop::test_checkout",
) -> FailureContext:
    excerpt = [
        line if isinstance(line, ExcerptLine) else ExcerptLine(number, line)
        for number, line in enumerate(lines, 1)
    ]
    return FailureContext(
        repo="Vish-2569/testpulse-demo",
        workflow="CI",
        job="tests (3.12)",
        branch="main",
        test_name=test_name,
        variant=None,
        failure_kind="test",
        error_message=message,
        signature="signature",
        occurrence_count=1,
        flaky_state=flaky_state,
        flaky_score=0.8 if flaky_state == "flaky" else None,
        excerpt_source="log",
        excerpt=excerpt,
    )


def log_context(name: str, flaky_state: str | None = None) -> FailureContext:
    """Build the context the way a log-based group sees a real fixture job log."""
    job = json.loads((LOGS / "index.json").read_text(encoding="utf-8"))[name]
    lines = clean_log((LOGS / name).read_text(encoding="utf-8"))
    excerpt, _ = redact_excerpt(extract_failure_excerpt("\n".join(lines), job["failed_step"]))
    evidence = [ExcerptLine(number, text) for number, text in excerpt.lines]
    message = next(
        (line.text[1:].strip() for line in evidence if line.text.startswith("E   ")), None
    )
    return context(evidence, message=message, flaky_state=flaky_state)


def assert_evidence_is_grounded(ctx: FailureContext, result) -> None:
    shown = {line.number: line.text for line in ctx.excerpt}
    rule = RULES_BY_ID[result.rule_id]
    assert len(result.evidence_lines) <= MAX_EVIDENCE
    assert list(result.evidence_text) == result.evidence_lines
    for number in result.evidence_lines:
        assert result.evidence_text[number] == shown[number]
        assert rule.matches(shown[number])


@pytest.mark.parametrize(
    "name,flaky_state,category,rule_id,cited",
    [
        ("timeout.log", None, "timeout", "timeout", 214),
        ("missing_dependency.log", None, "dependency", "dependency", 204),
        ("assertion_bug.log", None, "test_assertion", "test_assertion", 210),
        ("flaky_main.log", "flaky", "suspected_flaky", "flaky_history", 207),
    ],
)
def test_fixture_logs(name, flaky_state, category, rule_id, cited):
    ctx = log_context(name, flaky_state)
    result = categorise(ctx)
    assert (result.category, result.rule_id, result.status) == (category, rule_id, "verified")
    assert cited in result.evidence_lines
    assert_evidence_is_grounded(ctx, result)
    assert result.summary.startswith("tests.test_shop::test_checkout ")
    assert ctx.error_message in result.summary


def test_flaky_history_cites_error_markers_not_passing_tests():
    result = categorise(log_context("flaky_main.log", "flaky"))
    # "test_negative_price_raises_value_error PASSED" must not count as an error line.
    assert result.evidence_lines == [197, 207, 212, 214]


def test_limitation_flaky_log_without_history_is_timeout():
    """Documented limitation: text alone cannot tell an intermittent failure from a timeout.

    The flaky test fails with "Simulated inventory sync timeout", so without Phase 3
    history the rules report a timeout. Only flaky_state="flaky" turns it into
    suspected_flaky (see test_fixture_logs).
    """
    result = categorise(log_context("flaky_main.log"))
    assert (result.category, result.rule_id) == ("timeout", "timeout")
    assert result.category != "suspected_flaky"
    assert result.evidence_lines == [206, 207, 212]


def test_assertion_log_ignores_the_other_failures_timeout_text():
    # assertion_bug.log also prints the flaky test's "Simulated inventory sync timeout".
    # The group's own message is checked first, so its assertion wins over that line.
    ctx = log_context("assertion_bug.log")
    assert any("sync timeout" in line.text for line in ctx.excerpt)
    assert categorise(ctx).category == "test_assertion"


@pytest.mark.parametrize(
    "line",
    [
        # Short ids: real GitHub log lines in test names would be read as workflow annotations.
        pytest.param("##[error]The runner has received a shutdown signal.", id="runner-shutdown"),
        pytest.param(
            "The self-hosted runner lost communication with the server.", id="runner-lost"
        ),
        pytest.param("##[error]The operation was canceled.", id="operation-canceled"),
        pytest.param("OSError: [Errno 28] No space left on device", id="disk-full"),
        pytest.param("##[error]Process completed with exit code 137.", id="exit-137"),
        pytest.param(
            "/home/runner/work/_temp/step.sh: line 1:  2412 Killed  pytest -n 4", id="oom-killed"
        ),
        pytest.param(
            "fatal: unable to access 'https://github.com/x/y/': Could not resolve host: github.com",
            id="dns-failure",
        ),
        pytest.param(
            "npm ERR! network read ECONNRESET while fetching https://registry.npmjs.org/react",
            id="npm-econnreset",
        ),
        pytest.param(
            "ConnectionError: HTTPSConnectionPool(host='pypi.org', port=443): reset",
            id="pypi-connection-error",
        ),
    ],
)
def test_infrastructure(line):
    result = categorise(context(["Run tests", line]))
    assert (result.category, result.rule_id, result.evidence_lines) == (
        "infrastructure",
        "infrastructure",
        [2],
    )


def test_connection_errors_outside_registries_are_not_infrastructure():
    line = "requests.exceptions.ConnectionError: localhost:8080 refused the connection"
    assert categorise(context([line])).category == "unknown"


@pytest.mark.parametrize(
    "line",
    [
        "ImportError: cannot import name 'Cart' from 'shop'",
        "ERROR: No matching distribution found for babel==99.0",
        "ERROR: Could not find a version that satisfies the requirement babel==99.0",
        "Error: Cannot find module 'left-pad'",
        "npm ERR! code E404",
        "npm ERR! 404 Not Found - GET https://registry.npmjs.org/left-pad-typo",
    ],
)
def test_dependency(line):
    assert categorise(context([line])).rule_id == "dependency"


@pytest.mark.parametrize(
    "line",
    [
        "SyntaxError: invalid syntax",
        "src/app.ts(4,7): error TS2322: Type 'string' is not assignable to type 'number'.",
        "[ERROR] COMPILATION FAILED",
        "Build failed with 2 errors",
        "main.c:(.text+0x15): undefined reference to `missing_symbol'",
        "clang: error: linker command failed with exit code 1",
        "collect2: error: ld returned 1 exit status",
    ],
)
def test_build_or_compile(line):
    assert categorise(context([line])).rule_id == "build_or_compile"


@pytest.mark.parametrize(
    "line",
    [
        "RuntimeError: environment variable DATABASE_URL is not set",
        "KeyError: 'STRIPE_API_KEY'",
        "cp: cannot create regular file '/etc/app.conf': Permission denied",
        "gh: Bad credentials (HTTP 401)",
        "requests.exceptions.HTTPError: 403 Client Error: Forbidden for url",
        "Error: API responded with HTTP 401",
    ],
)
def test_configuration(line):
    assert categorise(context([line])).rule_id == "configuration"


def test_lowercase_key_error_is_not_configuration():
    assert categorise(context(["KeyError: 'quantity'"])).category == "unknown"


@pytest.mark.parametrize(
    "line",
    [
        "TimeoutError: inventory call timed out",
        "E   Failed: Timeout (>2.0s) from pytest-timeout.",
        "The job running on runner X has exceeded the maximum execution time of 360 minutes.",
    ],
)
def test_timeout(line):
    assert categorise(context([line])).rule_id == "timeout"


def test_timeout_ignores_plugin_versions_and_decorators():
    lines = ["plugins: timeout-2.4.0", "    @pytest.mark.timeout(2)", "pytest-timeout-2.4.0"]
    assert categorise(context(lines)).category == "unknown"


@pytest.mark.parametrize(
    "line",
    [
        "E       assert 4.5 == 6",
        "tests/test_cart.py:31: AssertionError",
        "AssertionError: expected 1 to be 2 // Object.is equality",
        "    expect(received).toEqual(expected) // deep equality",
    ],
)
def test_test_assertion(line):
    assert categorise(context([line])).rule_id == "test_assertion"


def test_random_text_is_unknown_and_weak():
    ctx = context(["lorem ipsum dolor", "sit amet"], message="lorem ipsum dolor")
    result = categorise(ctx)
    assert (result.category, result.rule_id, result.status) == ("unknown", "unknown", "weak")
    assert result.evidence_lines == [] and result.evidence_text == {}
    assert "lorem ipsum dolor" in result.summary


def test_message_match_without_cited_line_is_weak():
    # A JUnit message can match while the stored excerpt shows nothing to cite.
    result = categorise(context(["(no output)"], message="TimeoutError: sync took too long"))
    assert (result.rule_id, result.status) == ("timeout", "weak")


def test_priority_dependency_beats_assertion():
    lines = ["E   ModuleNotFoundError: No module named 'babel'", "E   AssertionError: 1 != 2"]
    for message in (None, "ModuleNotFoundError then AssertionError"):
        result = categorise(context(lines, message=message))
        assert (result.category, result.evidence_lines) == ("dependency", [1])


def test_priority_follows_rule_order_within_the_excerpt():
    lines = [
        "E   AssertionError: 1 != 2",
        "TimeoutError: timed out",
        "KeyError: 'API_TOKEN'",
        "SyntaxError: invalid syntax",
        "ModuleNotFoundError: No module named 'x'",
        "No space left on device",
    ]
    expected = [
        "infrastructure",
        "dependency",
        "build_or_compile",
        "configuration",
        "timeout",
        "test_assertion",
    ]
    for category in expected:
        assert categorise(context(lines)).category == category
        lines = [line for line in lines if not RULES_BY_ID[category].matches(line)]


def test_flaky_history_beats_everything():
    lines = ["No space left on device", "ModuleNotFoundError: No module named 'x'"]
    result = categorise(context(lines, message=lines[0], flaky_state="flaky"))
    assert (result.category, result.rule_id) == ("suspected_flaky", "flaky_history")
    assert result.evidence_lines == [2]
    for state in ("stable", "failing", None):
        assert categorise(context(lines, flaky_state=state)).category == "infrastructure"


def test_evidence_is_capped_in_excerpt_order():
    lines = [f"E   AssertionError: case {n}" for n in range(25)]
    excerpt = [ExcerptLine(100 + 2 * n, text) for n, text in enumerate(lines)]
    ctx = context(excerpt)
    result = categorise(ctx)
    assert result.evidence_lines == [100 + 2 * n for n in range(MAX_EVIDENCE)]
    assert_evidence_is_grounded(ctx, result)


@pytest.mark.parametrize(
    "name", ["timeout.log", "missing_dependency.log", "assertion_bug.log", "flaky_main.log"]
)
def test_deterministic(name):
    ctx = log_context(name)
    first = categorise(ctx)
    assert categorise(copy.deepcopy(ctx)) == first
    assert categorise(ctx) == first


def test_text_comes_only_from_the_context_and_is_redacted():
    token = "ghp" + "_" + "B" * 36
    ctx = context([f"E   AssertionError: token {token} rejected"], message=f"token {token}")
    result = categorise(ctx)
    for text in (result.summary, result.next_step, *result.evidence_text.values()):
        assert token not in text
    assert "[REDACTED:github_token]" in result.summary
    for rule in (*RULES, UNKNOWN):
        # Templates never name files; only the context can contribute references.
        assert not _REFERENCE.findall(rule.summary + rule.next_step)


def test_rules_version():
    assert RULES_VERSION == "r1"
    assert [rule.rule_id for rule in RULES] == [
        "flaky_history",
        "infrastructure",
        "dependency",
        "build_or_compile",
        "configuration",
        "timeout",
        "test_assertion",
    ]
