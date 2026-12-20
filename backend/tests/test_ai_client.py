import json
import logging
from types import SimpleNamespace

import httpx
import httpx2
import pytest
from google.genai import errors

from app.ai import client as ai_client
from app.ai.client import (
    AIConfigError,
    AIResponseInvalid,
    AIUnavailable,
    FakeAIClient,
    GeminiClient,
    get_ai_client,
)
from app.ai.schema import AnalysisOut
from app.config import get_settings

API_KEY = "test-key-" + "s3cr3t-value"
MODEL = "test-model"
VALID = {
    "category": "suspected_flaky",
    "summary": "test_inventory_sync_is_flaky failed with a simulated timeout.",
    "likely_cause": "The test fails randomly by design (FLAKY_RATE).",
    "next_step": "Quarantine the test or remove the random failure.",
    "evidence_lines": [205, 212],
    "confidence": 0.8,
}


def client_returning(monkeypatch, reply=None, *, error=None, tokens=(120, 45)):
    gemini = GeminiClient(API_KEY, MODEL)

    def fake_generate(prompt):
        if error is not None:
            raise error
        return reply, *tokens

    monkeypatch.setattr(gemini, "_generate", fake_generate)
    return gemini


def test_valid_reply_parses(monkeypatch):
    result = client_returning(monkeypatch, json.dumps(VALID)).analyze("prompt")
    assert result.analysis == AnalysisOut(**VALID)
    assert result.analysis.category == "suspected_flaky"
    assert result.analysis.evidence_lines == [205, 212]
    assert result.raw_text == json.dumps(VALID)
    assert result.model == MODEL


def test_invalid_json_keeps_raw_text(monkeypatch):
    with pytest.raises(AIResponseInvalid) as error:
        client_returning(monkeypatch, "Sorry, here is my analysis: ...").analyze("prompt")
    assert error.value.raw_text == "Sorry, here is my analysis: ..."


@pytest.mark.parametrize(
    "changes",
    [
        {"category": "network"},
        {"evidence_lines": []},
        {"evidence_lines": [0, 3]},
        {"evidence_lines": list(range(1, 12))},
        {"confidence": 1.5},
        {"summary": "x" * 301},
    ],
)
def test_schema_violations_are_rejected(monkeypatch, changes):
    reply = json.dumps({**VALID, **changes})
    with pytest.raises(AIResponseInvalid) as error:
        client_returning(monkeypatch, reply).analyze("prompt")
    assert error.value.raw_text == reply


def test_missing_field_and_empty_reply_are_rejected(monkeypatch):
    incomplete = {key: value for key, value in VALID.items() if key != "next_step"}
    with pytest.raises(AIResponseInvalid):
        client_returning(monkeypatch, json.dumps(incomplete)).analyze("prompt")
    with pytest.raises(AIResponseInvalid):
        client_returning(monkeypatch, "").analyze("prompt")


@pytest.mark.parametrize(
    "failure",
    [
        httpx.ReadTimeout("timed out"),
        httpx.ConnectError("connection refused"),
        TimeoutError("timed out"),
        ConnectionError("reset"),
        httpx2.ReadTimeout("timed out"),
        httpx2.ConnectError("connection refused"),
    ],
    ids=[
        "httpx-timeout",
        "httpx-connect",
        "timeout",
        "connection",
        "httpx2-timeout",
        "httpx2-connect",
    ],
)
def test_network_errors_are_unavailable(monkeypatch, failure):
    with pytest.raises(AIUnavailable):
        client_returning(monkeypatch, error=failure).analyze("prompt")


@pytest.mark.parametrize("code", [429, 500, 503])
def test_rate_limit_and_server_errors_are_unavailable(monkeypatch, code):
    cls = errors.ClientError if code < 500 else errors.ServerError
    failure = cls(code, {"error": {"code": code, "message": "try later", "status": "UNAVAILABLE"}})
    with pytest.raises(AIUnavailable, match=str(code)):
        client_returning(monkeypatch, error=failure).analyze("prompt")


def test_rejected_key_or_model_is_a_config_error(monkeypatch):
    failure = errors.ClientError(403, {"error": {"code": 403, "message": "denied"}})
    with pytest.raises(AIConfigError):
        client_returning(monkeypatch, error=failure).analyze("prompt")


def test_unexpected_errors_are_not_hidden(monkeypatch):
    with pytest.raises(KeyError):
        client_returning(monkeypatch, error=KeyError("bug")).analyze("prompt")


@pytest.fixture
def settings(monkeypatch):
    current = get_settings()
    monkeypatch.setattr(current, "AI_ENABLED", False)
    monkeypatch.setattr(current, "GEMINI_API_KEY", None)
    monkeypatch.setattr(current, "GEMINI_MODEL", None)
    return current


def test_factory_respects_settings(settings, monkeypatch):
    assert get_ai_client() is None
    monkeypatch.setattr(settings, "AI_ENABLED", True)
    with pytest.raises(AIConfigError, match="GEMINI_API_KEY"):
        get_ai_client()
    monkeypatch.setattr(settings, "GEMINI_API_KEY", API_KEY)
    with pytest.raises(AIConfigError, match="GEMINI_MODEL"):
        get_ai_client()
    monkeypatch.setattr(settings, "GEMINI_MODEL", "   ")
    with pytest.raises(AIConfigError, match="GEMINI_MODEL"):
        get_ai_client()
    monkeypatch.setattr(settings, "GEMINI_MODEL", MODEL)
    monkeypatch.setattr(settings, "AI_TEMPERATURE", 0.5)
    gemini = get_ai_client()
    assert isinstance(gemini, GeminiClient)
    assert (gemini.model, gemini._temperature) == (MODEL, 0.5)


def test_key_and_prompt_never_logged(monkeypatch, caplog):
    # The migration fixture's logging config disables loggers that already exist.
    monkeypatch.setattr(ai_client.logger, "disabled", False)
    caplog.set_level(logging.DEBUG)
    prompt = "PROMPT-MARKER excerpt contents"
    client_returning(monkeypatch, json.dumps(VALID)).analyze(prompt)
    with pytest.raises(AIUnavailable):
        client_returning(monkeypatch, error=httpx.ConnectError("refused")).analyze(prompt)
    with pytest.raises(AIConfigError):
        failure = errors.ClientError(403, {"error": {"code": 403, "message": "bad key"}})
        client_returning(monkeypatch, error=failure).analyze(prompt)

    assert any("latency_ms" in record.getMessage() for record in caplog.records)
    for text in [record.getMessage() for record in caplog.records] + [caplog.text]:
        assert API_KEY not in text
        assert "PROMPT-MARKER" not in text
        assert VALID["summary"] not in text


def test_result_has_latency_and_tokens(monkeypatch):
    result = client_returning(monkeypatch, json.dumps(VALID), tokens=(321, 54)).analyze("prompt")
    assert (result.input_tokens, result.output_tokens) == (321, 54)
    assert isinstance(result.latency_ms, int) and result.latency_ms >= 0


def test_fake_client_counts_calls_and_raises():
    fake = FakeAIClient(analysis=AnalysisOut(**VALID))
    assert fake.analyze("one").analysis.category == "suspected_flaky"
    assert fake.analyze("two").raw_text == AnalysisOut(**VALID).model_dump_json()
    assert (fake.calls, fake.prompts) == (2, ["one", "two"])
    failing = FakeAIClient(error=AIUnavailable("down"))
    with pytest.raises(AIUnavailable):
        failing.analyze("three")
    assert failing.calls == 1
    with pytest.raises(ValueError):
        FakeAIClient()


def test_smoke_script_refuses_when_disabled(settings, capsys):
    from scripts import ai_smoke

    with pytest.raises(SystemExit) as stop:
        ai_smoke.main([])
    assert "AI is disabled" in str(stop.value)
    prompt = ai_smoke.build_prompt(ai_smoke.build_context())
    assert "Simulated inventory sync timeout" in prompt.user
    assert prompt.char_count < 12_000
    assert "##[group]Run actions/checkout" not in prompt.user


GEMINI_HOST = "generativelanguage.googleapis.com"


def gemini_reply(text: str) -> dict:
    return {
        "candidates": [
            {"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": "STOP"}
        ],
        "usageMetadata": {"promptTokenCount": 11, "candidatesTokenCount": 7, "totalTokenCount": 18},
    }


@pytest.fixture
def gemini_endpoint(monkeypatch):
    """Answer the SDK's requests locally by replacing httpx2's transport.

    The real google-genai code runs unchanged up to the transport, and nothing leaves the
    machine. Without this fixture the conftest guard refuses the request.
    """
    calls = []
    endpoint = SimpleNamespace(
        calls=calls,
        reply=lambda request: httpx2.Response(
            200, json=gemini_reply(json.dumps(VALID)), request=request
        ),
    )

    def handle_request(self, request):
        assert request.url.host == GEMINI_HOST
        calls.append(request)
        return endpoint.reply(request)

    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", handle_request)
    return endpoint


def test_one_http_request_per_analyze_call(gemini_endpoint):
    gemini = GeminiClient(API_KEY, MODEL)
    gemini.analyze("first prompt")
    assert len(gemini_endpoint.calls) == 1
    gemini.analyze("second prompt")
    assert len(gemini_endpoint.calls) == 2


def test_sdk_request_is_well_formed(gemini_endpoint):
    gemini = GeminiClient(API_KEY, MODEL, temperature=0.2, timeout_seconds=12)
    result = gemini.analyze("PROMPT-MARKER")

    assert result.analysis == AnalysisOut(**VALID)
    assert (result.input_tokens, result.output_tokens) == (11, 7)
    (request,) = gemini_endpoint.calls
    assert request.url.path.endswith(f"/models/{MODEL}:generateContent")
    assert request.headers["x-goog-api-key"] == API_KEY
    assert API_KEY not in str(request.url)
    assert request.extensions["timeout"]["read"] == 12
    body = json.loads(request.read())
    config = body["generationConfig"]
    assert config["responseMimeType"] == "application/json"
    assert config["temperature"] == 0.2
    properties = config["responseSchema"]["properties"]
    assert properties["category"]["enum"] == list(
        AnalysisOut.model_fields["category"].annotation.__args__
    )
    # The SDK writes proto field names in snake_case; the API accepts either spelling.
    evidence = properties["evidence_lines"]
    assert int(evidence.get("min_items", evidence.get("minItems"))) == 1
    assert int(evidence.get("max_items", evidence.get("maxItems"))) == 10
    summary = properties["summary"]
    assert int(summary.get("max_length", summary.get("maxLength"))) == 300
    assert "PROMPT-MARKER" in json.dumps(body["contents"])


def test_sdk_keeps_system_instruction_separate(gemini_endpoint):
    from app.ai.prompt import build_prompt
    from scripts.ai_smoke import build_context

    prompt = build_prompt(build_context(inject=True))
    GeminiClient(API_KEY, MODEL).analyze(prompt)
    (request,) = gemini_endpoint.calls
    body = json.loads(request.read())
    assert body["systemInstruction"]["parts"] == [{"text": prompt.system}]
    (content,) = body["contents"]
    assert content["parts"] == [{"text": prompt.user}]


@pytest.mark.parametrize("code", [429, 503])
def test_sdk_errors_become_unavailable(gemini_endpoint, code):
    gemini_endpoint.reply = lambda request: httpx2.Response(
        code,
        json={"error": {"code": code, "message": "busy", "status": "UNAVAILABLE"}},
        request=request,
    )
    with pytest.raises(AIUnavailable, match=str(code)):
        GeminiClient(API_KEY, MODEL).analyze("prompt")
    # No retries inside the SDK: the worker decides when to try again.
    assert len(gemini_endpoint.calls) == 1


def test_sdk_connection_error_becomes_unavailable(gemini_endpoint):
    def refuse(request):
        raise httpx2.ConnectError("connection refused", request=request)

    gemini_endpoint.reply = refuse
    with pytest.raises(AIUnavailable):
        GeminiClient(API_KEY, MODEL).analyze("prompt")


def test_unmocked_sdk_call_is_blocked():
    # The session-wide guard in conftest refuses real requests made through httpx2.
    with pytest.raises(RuntimeError, match="Real network call blocked"):
        GeminiClient(API_KEY, MODEL).analyze("prompt")
