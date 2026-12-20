import pytest

from app.ai.analyze import analyze_failure
from app.ai.client import (
    AIConfigError,
    AIResponseInvalid,
    AIResult,
    AIUnavailable,
    FakeAIClient,
    GeminiClient,
)
from app.ai.prompt import build_prompt
from app.ai.schema import AnalysisOut
from app.config import get_settings
from scripts import ai_smoke


@pytest.fixture
def failure():
    ctx = ai_smoke.build_context()
    return build_prompt(ctx, 12_000), ctx


def answer(**changes):
    fields = {
        "category": "suspected_flaky",
        "summary": "A simulated inventory sync timeout failed the test.",
        "likely_cause": "The test injects random failures.",
        "next_step": "Control the random input.",
        "evidence_lines": [205, 206, 207],
        "confidence": 0.7,
    }
    return AnalysisOut(**(fields | changes))


def reply(analysis, inputs, outputs, latency):
    return AIResult(analysis, analysis.model_dump_json(), "test-model", inputs, outputs, latency)


def test_one_correction_only_sends_safe_reasons_and_sums_usage(failure):
    prompt, ctx = failure
    bad = answer(summary="DO NOT REPEAT THIS", evidence_lines=[999])
    client = FakeAIClient(responses=[reply(bad, 110, 21, 45), reply(answer(), 150, 32, 55)])
    result = analyze_failure(client, prompt, ctx)
    assert result.status == "verified" and result.analysis == answer()
    assert result.attempts == client.calls == 2
    assert result.attempt_errors == ["evidence_not_in_excerpt"]
    assert (result.model, result.prompt_version) == ("test-model", "v2")
    assert (result.input_tokens, result.output_tokens, result.latency_ms) == (260, 53, 100)
    first, second = client.prompts
    assert first == prompt
    assert second.user.startswith(first.user + "\n<correction>")
    assert second.user.endswith("Return the same JSON format.</correction>")
    assert "evidence_not_in_excerpt" in second.user and "L169–L214" in second.user
    assert bad.summary not in second.user
    assert second.system == first.system and second.line_numbers == first.line_numbers
    assert second.char_count == len(second.system) + len(second.user)


def test_invalid_response_then_good_reply(failure):
    invalid = AIResponseInvalid("private diagnostic", "RAW MODEL OUTPUT")
    client = FakeAIClient(responses=[invalid, reply(answer(), 5, 6, 7)])
    result = analyze_failure(client, *failure)
    assert result.status == "verified" and result.attempts == 2
    assert result.attempt_errors == ["invalid_response"]
    assert result.input_tokens is result.output_tokens is None
    assert "private diagnostic" not in client.last_prompt.user
    assert invalid.raw_text not in client.last_prompt.user


def test_invalid_json_usage_from_sdk_is_counted(monkeypatch, failure):
    client = GeminiClient("offline-only", "test-model")
    replies = iter([("not json", 80, 10), (answer().model_dump_json(), 95, 21)])
    monkeypatch.setattr(client, "_generate", lambda prompt: next(replies))
    result = analyze_failure(client, *failure)
    assert result.status == "verified" and result.attempts == 2
    assert (result.input_tokens, result.output_tokens) == (175, 31)


def test_two_rejected_replies_stop_without_a_third_call(failure):
    client = FakeAIClient(responses=[answer(evidence_lines=[999]), answer(summary="  "), answer()])
    result = analyze_failure(client, *failure)
    assert result.status == "rejected" and result.analysis is None
    assert result.attempt_errors == ["evidence_not_in_excerpt", "empty_field"]
    assert result.validation.errors == ["empty_field"]
    assert client.calls == result.attempts == 2


def test_two_unparseable_replies_have_no_validation(failure):
    client = FakeAIClient(error=AIResponseInvalid("bad", "untrusted text"))
    result = analyze_failure(client, *failure)
    assert result.attempt_errors == ["invalid_response", "invalid_response"]
    assert result.status == "rejected" and client.calls == 2
    assert result.analysis is result.validation is None


def test_weak_reply_is_cleaned_without_retry(failure):
    client = FakeAIClient(responses=[answer(evidence_lines=[202, 999, 202])])
    result = analyze_failure(client, *failure)
    assert result.status == "weak" and client.calls == result.attempts == 1
    assert result.attempt_errors == []
    assert result.analysis.evidence_lines == [202]
    assert result.validation.warnings == ["evidence_partly_invalid:202,999"]


def test_secret_redacted_in_accepted_output(failure):
    token = "ghp" + "_" + "A" * 36
    client = FakeAIClient(analysis=answer(next_step=f"Replace {token}"))
    result = analyze_failure(client, *failure)
    assert result.status == "weak" and client.calls == 1
    assert result.validation.warnings == ["output_contained_secret"]
    assert result.analysis.next_step == "Replace [REDACTED:github_token]"
    assert token not in repr(result)


@pytest.mark.parametrize("error", [AIUnavailable("offline"), AIConfigError("no model")])
def test_operational_errors_propagate_immediately(error, failure):
    client = FakeAIClient(responses=[error, answer()])
    with pytest.raises(type(error)):
        analyze_failure(client, *failure)
    assert client.calls == 1


def test_smoke_prints_only_validated_evidence_and_analysis(monkeypatch, capsys):
    fake = FakeAIClient(responses=[answer(summary=""), answer(next_step="password=hunter2")])
    monkeypatch.setattr(get_settings(), "AI_ENABLED", True)
    monkeypatch.setattr(get_settings(), "AI_MAX_PROMPT_CHARS", 12_000)
    monkeypatch.setattr(ai_smoke, "get_ai_client", lambda: fake)
    ai_smoke.main([])
    output = capsys.readouterr().out
    assert "status=weak attempts=2" in output
    assert "empty_field" in output and "output_contained_secret" in output
    assert "L207: E" in output and "Simulated inventory sync timeout" in output
    assert "[REDACTED:secret]" in output and "hunter2" not in output
    assert "model=fake-model prompt_version=v2" in output
