"""Check model claims against the exact, possibly truncated, prompt sent to the model."""

import re
from dataclasses import dataclass
from typing import Literal

from app.ai.prompt import BuiltPrompt, FailureContext
from app.ai.schema import AnalysisOut
from app.redaction import redact

Status = Literal["verified", "weak", "rejected"]
_CATEGORY_HINTS = {
    "dependency": (
        "modulenotfounderror",
        "importerror",
        "no matching distribution",
        "could not find a version",
    ),
    "timeout": ("timeout", "timed out", "deadline"),
    "build_or_compile": ("syntaxerror", "compile", "build failed", "error ts", "linker"),
    "suspected_flaky": ("random", "intermittent", "flaky"),
}
_LINE = re.compile(r"^L(\d+): (.*)$", re.MULTILINE)
_ERROR = re.compile(r"(?i:error|exception|failed|traceback|assert|timeout|timed out)|\bE   ")
# A pytest name such as test_inventory_sync shares words with "inventory sync".
_TOKEN = re.compile(r"[^\W_]{3,}")
_STOP_WORDS = frozenset(
    _TOKEN.findall(
        "and are but can for from had has have into its not the that this was were with "
        "could did does there when while test tests line file run job failed error exception"
    )
)
_REFERENCE = re.compile(
    r"(?<![\w./\\-])(?:"
    r"(?:[A-Za-z]:)?[/\\]?(?:[\w.-]+[/\\])+[\w.-]+\.[a-zA-Z]\w*(?::\d+)?"
    r"|[\w.-]+\.[a-zA-Z]\w*:\d+)\b"
)
_TEXT_FIELDS = ("summary", "likely_cause", "next_step")


def _safe_fields(analysis: AnalysisOut) -> dict[str, str]:
    return {field: redact(getattr(analysis, field)).text for field in _TEXT_FIELDS}


@dataclass
class ValidationResult:
    status: Status
    errors: list[str]
    warnings: list[str]
    evidence_lines: list[int]
    evidence_text: dict[int, str]

    def cleaned_analysis(self, analysis: AnalysisOut) -> AnalysisOut:
        """Return only safe fields and actual citations, without mutating the SDK reply."""
        if self.status == "rejected":
            raise ValueError("Cannot accept a rejected analysis")
        fields = _safe_fields(analysis)
        return analysis.model_copy(update={**fields, "evidence_lines": self.evidence_lines.copy()})


def _distinctive(text: str) -> set[str]:
    return set(_TOKEN.findall(text.casefold())) - _STOP_WORDS


def validate_analysis(
    analysis: AnalysisOut, prompt: BuiltPrompt, ctx: FailureContext
) -> ValidationResult:
    errors: list[str] = []
    warnings: list[str] = []
    excerpt = prompt.user.partition("<failure_excerpt>")[2].partition("</failure_excerpt>")[0]
    shown = {int(number): text for number, text in _LINE.findall(excerpt)}
    evidence: dict[int, str] = {}
    removed = []
    for number in sorted(analysis.evidence_lines):
        if number in evidence or number not in prompt.line_numbers or number not in shown:
            removed.append(number)
        else:
            evidence[number] = shown[number]
    if removed:
        warnings.append("evidence_partly_invalid:" + ",".join(map(str, removed)))
    if not evidence:
        errors.append("evidence_not_in_excerpt")
    else:
        tokens = _distinctive(ctx.error_message or "")
        if not any(
            _ERROR.search(line) or tokens & _distinctive(line) for line in evidence.values()
        ):
            warnings.append("evidence_weak")

    hints = _CATEGORY_HINTS.get(analysis.category)
    known_flaky = analysis.category == "suspected_flaky" and ctx.flaky_state == "flaky"
    log = excerpt.casefold()
    if hints and not known_flaky and not any(hint in log for hint in hints):
        warnings.append(f"category_mismatch:{analysis.category}")

    # Never echo unredacted output into a warning (including file references).
    fields = _safe_fields(analysis)
    if any(not value.strip() for value in fields.values()):
        errors.append("empty_field")
    if any(value != getattr(analysis, key) for key, value in fields.items()):
        warnings.append("output_contained_secret")
    prompt_text = prompt.system + "\n" + prompt.user
    references = _REFERENCE.findall("\n".join(fields.values()))
    for token in dict.fromkeys(references):
        if not re.search(r"(?<![\w-])" + re.escape(token) + r"(?![\w-])", prompt_text):
            warnings.append(f"ungrounded_reference:{token}")

    status = "rejected" if errors else "weak" if warnings else "verified"
    return ValidationResult(status, errors, warnings, list(evidence), evidence)
