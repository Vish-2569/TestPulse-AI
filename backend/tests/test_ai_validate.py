import json
from dataclasses import replace

import pytest

from app.ai.prompt import ExcerptLine, build_prompt
from app.ai.schema import AnalysisOut
from app.ai.validate import validate_analysis
from app.log_excerpt import extract_failure_excerpt
from app.redaction import redact_excerpt
from scripts.ai_smoke import LOGS, build_context


@pytest.fixture
def ctx():
    return build_context()


def check(ctx, **changes):
    fields = {
        "category": "suspected_flaky",
        "summary": "Inventory sync reported a simulated timeout.",
        "likely_cause": "The test calls pytest.fail based on a random value.",
        "next_step": "Replace randomness with a controlled input.",
        "evidence_lines": list(range(202, 208)),
        "confidence": 0.8,
    }
    return validate_analysis(AnalysisOut(**(fields | changes)), build_prompt(ctx, 12_000), ctx)


def test_real_log_is_verified_even_with_low_confidence(ctx):
    result = check(ctx, confidence=0.1)
    assert result.status == "verified"
    assert result.errors == result.warnings == []
    assert result.evidence_lines == list(range(202, 208))
    assert result.evidence_text == {
        line.number: line.text for line in ctx.excerpt if 202 <= line.number <= 207
    }


def test_partial_and_duplicate_citations_are_cleaned(ctx):
    result = check(ctx, evidence_lines=[207, 999, 202, 207])
    assert result.status == "weak"
    assert result.evidence_lines == [202, 207]
    assert list(result.evidence_text) == [202, 207]
    assert result.warnings == ["evidence_partly_invalid:207,999"]


def test_invalid_evidence_rejected_regardless_of_confidence(ctx):
    result = check(ctx, confidence=1.0, evidence_lines=[1, 999])
    assert result.status == "rejected"
    assert result.errors == ["evidence_not_in_excerpt"]
    assert result.evidence_lines == [] and result.evidence_text == {}


@pytest.mark.parametrize("field", ["summary", "likely_cause", "next_step"])
def test_blank_field_is_rejected(ctx, field):
    result = check(ctx, **{field: "  \t\n"})
    assert result.status == "rejected"
    assert result.errors == ["empty_field"]


def test_cachedir_is_weak_evidence(ctx):
    result = check(ctx, evidence_lines=[183])
    assert result.evidence_text == {183: "cachedir: .pytest_cache"}
    assert result.status == "weak"
    assert result.warnings == ["evidence_weak"]


def test_distinctive_token_but_not_stop_words_counts_as_evidence(ctx):
    ctx.error_message = "The inventory was unavailable"
    ctx.excerpt = [ExcerptLine(7, "The INVENTORY was offline"), ExcerptLine(8, "The host was idle")]
    assert check(ctx, category="unknown", evidence_lines=[7]).status == "verified"
    assert check(ctx, category="unknown", evidence_lines=[8]).warnings == ["evidence_weak"]


def test_category_checks_only_the_excerpt(ctx):
    ctx.error_message = "ModuleNotFoundError"
    result = check(ctx, category="dependency")
    assert result.status == "weak"
    assert result.warnings == ["category_mismatch:dependency"]
    assert check(ctx, category="build_or_compile").warnings == [
        "category_mismatch:build_or_compile"
    ]


@pytest.mark.parametrize(
    "filename,category,number",
    [
        ("timeout.log", "timeout", 214),
        ("missing_dependency.log", "dependency", 204),
    ],
)
def test_real_categories(ctx, filename, category, number):
    job = json.loads((LOGS / "index.json").read_text(encoding="utf-8"))[filename]
    excerpt = extract_failure_excerpt(
        (LOGS / filename).read_text(encoding="utf-8"), job["failed_step"]
    )
    safe, _ = redact_excerpt(excerpt)
    ctx.excerpt = [ExcerptLine(n, text) for n, text in safe.lines]
    ctx.error_message = None
    result = check(ctx, category=category, evidence_lines=[number])
    assert result.status == "verified"
    assert result.warnings == []


def test_flaky_annotation_can_supply_category_support(ctx):
    ctx.excerpt = [ExcerptLine(1, "##[error] Crash")]
    assert check(ctx, evidence_lines=[1]).warnings == ["category_mismatch:suspected_flaky"]
    assert check(replace(ctx, flaky_state="flaky"), evidence_lines=[1]).status == "verified"


def test_file_references_are_checked_in_all_fields(ctx):
    result = check(
        ctx,
        likely_cause="See src/payments.py and tests/test_flaky.py.",
        summary="Check test_flaky.py:11",
        next_step="Inspect payments.py:17.",
    )
    assert result.status == "weak"
    assert result.warnings == [
        "ungrounded_reference:src/payments.py",
        "ungrounded_reference:payments.py:17",
    ]


def test_evidence_is_the_redacted_clipped_prompt_not_the_original(ctx):
    ctx.excerpt = [ExcerptLine(8, "Error: password=hunter2 " + "x" * 700)]
    result = check(ctx, evidence_lines=[8], category="unknown")
    text = result.evidence_text[8]
    assert "[REDACTED:secret]" in text and "hunter2" not in text
    assert text.endswith("…") and len(f"L8: {text}") == 500


def test_line_cut_from_the_prompt_is_not_valid_evidence(ctx):
    ctx.excerpt = [ExcerptLine(i, "ordinary log entry") for i in range(1, 2001)]
    result = check(ctx, evidence_lines=[1], category="unknown")
    assert result.errors == ["evidence_not_in_excerpt"]
