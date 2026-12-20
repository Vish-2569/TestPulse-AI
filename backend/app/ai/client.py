"""Gemini client returning a validated AnalysisOut. Tests replace GeminiClient._generate."""

import logging
import time
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass

import httpx
from pydantic import ValidationError

from app.ai.prompt import BuiltPrompt
from app.ai.schema import AnalysisOut
from app.config import get_settings

logger = logging.getLogger(__name__)
logging.getLogger("google_genai").setLevel(logging.WARNING)

# google-genai sends requests through httpx2, a fork of httpx with its own exception classes.
try:
    import httpx2
except ImportError:  # pragma: no cover - httpx2 is a dependency of google-genai
    httpx2 = None
_TRANSPORT_ERRORS: tuple[type[BaseException], ...] = (
    httpx.TransportError,
    TimeoutError,
    ConnectionError,
)
if httpx2 is not None:
    _TRANSPORT_ERRORS += (httpx2.TransportError,)


class AIError(Exception):
    """Base class for AI analysis errors."""


class AIConfigError(AIError):
    """AI is enabled but the key or model is missing or rejected."""


class AIUnavailable(AIError):
    """The service could not answer now: network error, timeout, 5xx or rate limit."""


class AIResponseInvalid(AIError):
    """The reply is not valid JSON for AnalysisOut. raw_text keeps the reply."""

    def __init__(
        self,
        message: str,
        raw_text: str,
        *,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        latency_ms: int = 0,
    ) -> None:
        super().__init__(message)
        self.raw_text = raw_text
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        self.latency_ms = latency_ms


@dataclass
class AIResult:
    analysis: AnalysisOut
    raw_text: str
    model: str
    input_tokens: int | None
    output_tokens: int | None
    latency_ms: int


def _translate_sdk_error(exc: Exception) -> Exception | None:
    """Map an error from the SDK call to our exceptions; None if it is not recognised."""
    from google.genai import errors

    if isinstance(exc, errors.APIError):
        if exc.code == 429 or exc.code >= 500:
            return AIUnavailable(f"Gemini unavailable (HTTP {exc.code})")
        if exc.code in (401, 403, 404):
            return AIConfigError(
                f"Gemini rejected the request (HTTP {exc.code}); check GEMINI_API_KEY and GEMINI_MODEL"
            )
        return AIError(f"Gemini rejected the request (HTTP {exc.code})")
    return None


class GeminiClient:
    def __init__(
        self,
        api_key: str | None,
        model: str | None,
        *,
        temperature: float = 0.2,
        timeout_seconds: float = 30.0,
    ) -> None:
        if not api_key or not api_key.strip():
            raise AIConfigError("AI is enabled but GEMINI_API_KEY is not set")
        if not model or not model.strip():
            raise AIConfigError("AI is enabled but GEMINI_MODEL is not set")
        self.model = model.strip()
        self._api_key = api_key.strip()
        self._temperature = temperature
        self._timeout_seconds = timeout_seconds
        self._sdk_client = None

    def _generate(self, prompt: BuiltPrompt | str) -> tuple[str, int | None, int | None]:
        """The only SDK call: return the reply text and the input/output token counts."""
        from google import genai
        from google.genai import types

        if self._sdk_client is None:
            # No retry_options: the SDK then makes a single attempt; the worker owns retries.
            self._sdk_client = genai.Client(
                api_key=self._api_key,
                http_options=types.HttpOptions(timeout=int(self._timeout_seconds * 1000)),
            )
        response = self._sdk_client.models.generate_content(
            model=self.model,
            contents=prompt.user if isinstance(prompt, BuiltPrompt) else prompt,
            config=types.GenerateContentConfig(
                automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
                system_instruction=prompt.system if isinstance(prompt, BuiltPrompt) else None,
                temperature=self._temperature,
                response_mime_type="application/json",
                response_schema=AnalysisOut,
            ),
        )
        usage = response.usage_metadata
        return (
            response.text or "",
            usage.prompt_token_count if usage else None,
            usage.candidates_token_count if usage else None,
        )

    def analyze(self, prompt: BuiltPrompt | str) -> AIResult:
        started = time.perf_counter()
        try:
            text, input_tokens, output_tokens = self._generate(prompt)
        except _TRANSPORT_ERRORS as exc:
            logger.warning(
                "Gemini request failed: model=%s error=%s", self.model, type(exc).__name__
            )
            raise AIUnavailable(f"Gemini request failed: {type(exc).__name__}") from exc
        except Exception as exc:
            translated = _translate_sdk_error(exc)
            if translated is None:
                raise
            logger.warning("Gemini request failed: model=%s error=%s", self.model, translated)
            raise translated from exc
        latency_ms = round((time.perf_counter() - started) * 1000)
        # Log metadata only: never the key, the prompt or the reply.
        logger.info(
            "Gemini analysis: model=%s latency_ms=%s input_tokens=%s output_tokens=%s",
            self.model,
            latency_ms,
            input_tokens,
            output_tokens,
        )
        try:
            analysis = AnalysisOut.model_validate_json(text)
        except ValidationError as exc:
            raise AIResponseInvalid(
                f"Gemini reply does not match AnalysisOut ({exc.error_count()} errors)",
                text,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                latency_ms=latency_ms,
            ) from exc
        return AIResult(
            analysis=analysis,
            raw_text=text,
            model=self.model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=latency_ms,
        )


class FakeAIClient:
    """Repeat a configured reply, or consume an explicit sequence of replies and errors."""

    def __init__(
        self,
        analysis: AnalysisOut | None = None,
        error: Exception | None = None,
        model: str = "fake-model",
        *,
        responses: Iterable[AnalysisOut | AIResult | Exception] | None = None,
    ) -> None:
        self._responses = deque(responses) if responses is not None else None
        if not self._responses and analysis is None and error is None:
            raise ValueError("FakeAIClient needs an analysis, an error or queued responses")
        self.analysis = analysis
        self.error = error
        self.model = model
        self.calls = 0
        self.prompts: list[BuiltPrompt | str] = []

    @property
    def last_prompt(self) -> BuiltPrompt | str | None:
        return self.prompts[-1] if self.prompts else None

    def analyze(self, prompt: BuiltPrompt | str) -> AIResult:
        self.calls += 1
        self.prompts.append(prompt)
        if self._responses is not None:
            if not self._responses:
                raise AssertionError("Unexpected AI call: response queue exhausted")
            reply = self._responses.popleft()
        else:
            reply = self.error if self.error is not None else self.analysis
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, AIResult):
            return reply
        return AIResult(
            analysis=reply,
            raw_text=reply.model_dump_json(),
            model=self.model,
            input_tokens=None,
            output_tokens=None,
            latency_ms=0,
        )


def get_ai_client() -> GeminiClient | None:
    """A GeminiClient when AI_ENABLED is true, otherwise None."""
    settings = get_settings()
    if not settings.AI_ENABLED:
        return None
    return GeminiClient(
        settings.GEMINI_API_KEY,
        settings.GEMINI_MODEL,
        temperature=settings.AI_TEMPERATURE,
        timeout_seconds=settings.AI_TIMEOUT_SECONDS,
    )
