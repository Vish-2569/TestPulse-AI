"""Validate one analysis, allowing a single correction for an unusable answer."""

from dataclasses import dataclass, replace

from app.ai.client import AIResponseInvalid, FakeAIClient, GeminiClient
from app.ai.prompt import BuiltPrompt, FailureContext
from app.ai.schema import AnalysisOut
from app.ai.validate import Status, ValidationResult, validate_analysis


@dataclass
class AnalysisOutcome:
    status: Status
    analysis: AnalysisOut | None
    validation: ValidationResult | None
    attempts: int
    attempt_errors: list[str]
    model: str
    prompt_version: str
    input_tokens: int | None
    output_tokens: int | None
    latency_ms: int


def _corrected_prompt(prompt: BuiltPrompt, reason: str) -> BuiltPrompt:
    numbers = prompt.line_numbers
    bounds = f" (L{min(numbers)}–L{max(numbers)})" if numbers else ""
    user = (
        f"{prompt.user}\n<correction>Your previous answer was rejected: {reason}. "
        f"Use only line numbers shown as L<number> in the excerpt{bounds}. "
        "Return the same JSON format.</correction>"
    )
    return replace(prompt, user=user, char_count=len(prompt.system) + len(user))


def _add_tokens(total: int | None, count: int | None) -> int | None:
    # Partial usage would under-report the cost of an analysis.
    return None if total is None or count is None else total + count


def analyze_failure(
    client: GeminiClient | FakeAIClient,
    prompt: BuiltPrompt,
    ctx: FailureContext,
    *,
    allow_correction: bool = True,
) -> AnalysisOutcome:
    current = prompt
    errors: list[str] = []
    input_tokens: int | None = 0
    output_tokens: int | None = 0
    latency_ms = 0
    analysis = None
    model = client.model
    for attempt in (1, 2):
        try:
            reply = client.analyze(current)
        except AIResponseInvalid as exc:
            # Neither exception messages nor raw model output belong in the correction.
            usage = exc
            validation = None
            errors.append("invalid_response")
        else:
            usage = reply
            model = reply.model
            validation = validate_analysis(reply.analysis, current, ctx)
            if validation.status == "rejected":
                errors.append(", ".join(validation.errors))
            else:
                analysis = validation.cleaned_analysis(reply.analysis)

        input_tokens = _add_tokens(input_tokens, usage.input_tokens)
        output_tokens = _add_tokens(output_tokens, usage.output_tokens)
        latency_ms += usage.latency_ms
        if analysis is not None or not allow_correction:
            break
        if attempt == 1:
            current = _corrected_prompt(prompt, errors[-1])

    return AnalysisOutcome(
        status=validation.status if validation else "rejected",
        analysis=analysis,
        validation=validation,
        attempts=attempt,
        attempt_errors=errors,
        model=model,
        prompt_version=prompt.version,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        latency_ms=latency_ms,
    )
