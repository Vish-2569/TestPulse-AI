"""Send ONE redacted failure excerpt to Gemini: `python -m scripts.ai_smoke`.

Manual check only; it needs AI_ENABLED=true, GEMINI_API_KEY and GEMINI_MODEL.
"""

import json
import sys
from pathlib import Path

from app.ai.client import AIError, get_ai_client
from app.config import get_settings
from app.log_excerpt import extract_failure_excerpt, render
from app.redaction import redact_excerpt

LOGS = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "logs"
INSTRUCTIONS = """You are a CI failure triage assistant.
Below is a redacted excerpt of a failed GitHub Actions job log. Each line starts with its
line number followed by " | ". Identify the most likely root cause. Use only the excerpt.
Reply with JSON only. In evidence_lines, list the line numbers that support your answer.

Excerpt:
"""


def build_prompt() -> str:
    index = json.loads((LOGS / "index.json").read_text(encoding="utf-8"))
    log = (LOGS / "flaky_main.log").read_text(encoding="utf-8")
    # extract_failure_excerpt runs the log through clean_log before selecting lines.
    excerpt = extract_failure_excerpt(log, index["flaky_main.log"]["failed_step"])
    redacted, _ = redact_excerpt(excerpt)
    return INSTRUCTIONS + render(redacted)


def main() -> None:
    if not get_settings().AI_ENABLED:
        sys.exit(
            "AI is disabled. Set AI_ENABLED=true, GEMINI_API_KEY and GEMINI_MODEL in .env first."
        )
    try:
        client = get_ai_client()
        prompt = build_prompt()
        print(f"Sending {len(prompt)} characters of redacted excerpt to {client.model}...")
        result = client.analyze(prompt)
    except AIError as exc:
        sys.exit(f"AI analysis failed: {exc}")
    print(result.analysis.model_dump_json(indent=2))
    print(
        f"model={result.model} input_tokens={result.input_tokens} "
        f"output_tokens={result.output_tokens} latency_ms={result.latency_ms}"
    )


if __name__ == "__main__":
    main()
