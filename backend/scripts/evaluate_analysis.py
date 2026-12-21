"""Evaluate the rules categoriser and the AI analysis on the frozen labelled dataset.

Run with `python -m scripts.evaluate_analysis [--mode rules|ai|both] [--delay 5] [--max-calls 70]
[--refresh]`. AI answers are cached per item in test-results/, so a re-run only calls Gemini for
items without a cached answer. Writes docs/ai-evaluation.md and test-results/eval_results.json.
"""

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path

from app.ai import prompt, rules
from app.ai.analyze import analyze_failure
from app.ai.client import (
    AIConfigError,
    AIError,
    AIUnavailable,
    FakeAIClient,
    GeminiClient,
    get_ai_client,
)
from app.ai.prompt import ExcerptLine, FailureContext
from app.config import get_settings
from app.normalise import build_signature
from scripts import eval_dataset_report
from scripts.eval_metrics import (
    BUCKETS,
    NONE_LABEL,
    Scored,
    accuracy,
    accuracy_by_bucket,
    agreement,
    confusion_matrix,
    per_category,
    percentile,
)

ROOT = Path(__file__).resolve().parents[2]
RESULTS_DIR = ROOT / "test-results"
REPORT = ROOT / "docs" / "ai-evaluation.md"
RESULTS = RESULTS_DIR / "eval_results.json"
BACKOFF_SECONDS = (10, 30, 60)
COMPLETE = ("verified", "weak", "rejected")
USABLE = ("verified", "weak")
CATEGORIES = eval_dataset_report.CATEGORIES
ANALYSIS_HEADING = "## Analysis"
Client = GeminiClient | FakeAIClient


class BudgetExhausted(Exception):
    """--max-calls is used up; remaining items are skipped, not failed."""


class BudgetedClient:
    """Counts every Gemini request against --max-calls and spaces requests by --delay."""

    def __init__(self, client: Client, max_calls: int, delay: float, sleep: Callable) -> None:
        self._client = client
        self.max_calls = max_calls
        self._delay = delay
        self._sleep = sleep
        self.calls = 0

    @property
    def model(self) -> str:
        return self._client.model

    @property
    def remaining(self) -> int:
        return self.max_calls - self.calls

    def analyze(self, built):
        if self.remaining <= 0:
            raise BudgetExhausted
        if self.calls and self._delay:
            self._sleep(self._delay)
        self.calls += 1
        return self._client.analyze(built)


def item_context(item: dict) -> FailureContext:
    excerpt = [ExcerptLine(number, text) for number, text in enumerate(item["excerpt"], 1)]
    return FailureContext(
        repo="eval",
        workflow=None,
        job=None,
        branch=None,
        test_name=item["test_name"],
        variant=None,
        failure_kind="test" if item["test_name"] else "job",
        error_message=item["error_message"],
        signature=build_signature("\n".join(item["excerpt"])),
        occurrence_count=1,
        flaky_state=item["flaky_state"],
        flaky_score=None,
        excerpt_source=item["excerpt_source"],
        excerpt=excerpt,
    )


def run_rules(items: Sequence[dict]) -> dict[str, dict]:
    results = {}
    for item in items:
        result = rules.categorise(item_context(item))
        results[item["id"]] = {
            "category": result.category,
            "rule_id": result.rule_id,
            "status": result.status,
            "evidence_lines": result.evidence_lines,
        }
    return results


def cache_path(model: str, prompt_version: str, directory: Path = RESULTS_DIR) -> Path:
    safe_model = re.sub(r"[^A-Za-z0-9.-]+", "-", model)
    return directory / f"eval_cache_{safe_model}_{prompt_version}.json"


def load_cache(path: Path) -> dict[str, dict]:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def save_cache(path: Path, cache: dict[str, dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _record(outcome, prompt_hash: str, retries: int) -> dict:
    answer = outcome.analysis
    validation = outcome.validation
    return {
        "status": outcome.status,
        "category": answer.category if answer else None,
        "summary": answer.summary if answer else None,
        "likely_cause": answer.likely_cause if answer else None,
        "next_step": answer.next_step if answer else None,
        "confidence": answer.confidence if answer else None,
        "evidence_lines": validation.evidence_lines if validation and answer else [],
        "warnings": validation.warnings if validation else [],
        "errors": outcome.attempt_errors,
        "attempts": outcome.attempts,
        "retries": retries,
        "input_tokens": outcome.input_tokens,
        "output_tokens": outcome.output_tokens,
        "latency_ms": outcome.latency_ms,
        "model": outcome.model,
        "prompt_version": outcome.prompt_version,
        "prompt_hash": prompt_hash,
    }


def run_ai(
    items: Sequence[dict],
    client: Client,
    *,
    cache_file: Path,
    max_calls: int = 70,
    delay: float = 5.0,
    refresh: bool = False,
    sleep: Callable[[float], None] = time.sleep,
    log: Callable[[str], None] = lambda message: None,
) -> tuple[dict[str, dict], dict]:
    """Return per-item AI records and run statistics. AIConfigError aborts the run."""
    cache = load_cache(cache_file)
    budget = BudgetedClient(client, max_calls, delay, sleep)
    records: dict[str, dict] = {}
    stats = Counter()
    for position, item in enumerate(items, 1):
        context = item_context(item)
        built = prompt.build_prompt(context)
        prompt_hash = hashlib.sha256((built.system + built.user).encode()).hexdigest()
        cached = cache.get(item["id"])
        if not refresh and cached and cached.get("prompt_hash") == prompt_hash:
            records[item["id"]] = {**cached, "cached": True}
            stats["cache_hits"] += 1
            log(f"[{position}/{len(items)}] {item['id']}: {cached['status']} (cached)")
            continue

        record = None
        retries = 0
        for attempt in range(len(BACKOFF_SECONDS) + 1):
            if budget.remaining <= 0:
                record = {"status": "skipped", "reason": "max-calls reached", "retries": retries}
                break
            try:
                outcome = analyze_failure(
                    budget, built, context, allow_correction=budget.remaining >= 2
                )
            except BudgetExhausted:
                record = {"status": "skipped", "reason": "max-calls reached", "retries": retries}
                break
            except AIUnavailable as exc:
                if attempt == len(BACKOFF_SECONDS):
                    record = {"status": "unavailable", "reason": str(exc), "retries": retries}
                    break
                retries += 1
                log(f"  {item['id']}: {exc}; retrying in {BACKOFF_SECONDS[attempt]}s")
                sleep(BACKOFF_SECONDS[attempt])
            except AIConfigError:
                raise
            except AIError as exc:
                record = {"status": "error", "reason": str(exc), "retries": retries}
                break
            else:
                record = _record(outcome, prompt_hash, retries)
                cache[item["id"]] = record
                save_cache(cache_file, cache)
                break
        stats["retries"] += retries
        records[item["id"]] = {**record, "cached": False}
        log(f"[{position}/{len(items)}] {item['id']}: {record['status']}")
    stats["calls"] = budget.calls
    return records, dict(stats)


def _scored(item: dict, predicted: str | None) -> Scored:
    return Scored(item["expected_category"], tuple(item["acceptable"]), predicted)


def _slices(pairs: list[tuple[dict, Scored]]) -> dict[str, dict]:
    def where(condition) -> dict:
        return accuracy([scored for item, scored in pairs if condition(item)])

    return {
        "overall": accuracy([scored for _, scored in pairs]),
        "real": where(lambda item: item["origin"] == "real"),
        "curated": where(lambda item: item["origin"] == "curated"),
        "ambiguous": where(lambda item: item["ambiguous"]),
        "clear": where(lambda item: not item["ambiguous"]),
    }


def _system_metrics(pairs: list[tuple[dict, Scored]]) -> dict:
    rows = [scored for _, scored in pairs]
    return {
        "accuracy": _slices(pairs),
        "per_category": per_category(rows, CATEGORIES),
        "confusion": confusion_matrix(rows, CATEGORIES),
    }


def policy_choice(rules_result: dict, ai_record: dict | None) -> tuple[str, str]:
    """Production policy: a usable AI answer (verified/weak), otherwise the rules result."""
    if ai_record is not None and ai_record["status"] in USABLE:
        return ai_record["category"], "ai"
    return rules_result["category"], "rules"


def compute_metrics(
    items: Sequence[dict], rules_results: dict[str, dict], ai_records: dict[str, dict] | None
) -> dict:
    metrics: dict = {
        "rules": _system_metrics(
            [(item, _scored(item, rules_results[item["id"]]["category"])) for item in items]
        )
    }
    if ai_records is None:
        return metrics

    answered = [item for item in items if ai_records[item["id"]]["status"] in COMPLETE]
    ai_pairs = [(item, _scored(item, ai_records[item["id"]]["category"])) for item in answered]
    metrics["ai"] = _system_metrics(ai_pairs)
    by_status = {}
    for status in COMPLETE:
        rows = [scored for item, scored in ai_pairs if ai_records[item["id"]]["status"] == status]
        by_status[status] = accuracy(rows)
    records = [ai_records[item["id"]] for item in answered]
    tokens = [
        record["input_tokens"] + record["output_tokens"]
        for record in records
        if record["input_tokens"] is not None and record["output_tokens"] is not None
    ]
    latencies = [record["latency_ms"] for record in records]
    metrics["ai_details"] = {
        "by_status": by_status,
        "by_confidence": accuracy_by_bucket(
            [(scored, ai_records[item["id"]]["confidence"]) for item, scored in ai_pairs]
        ),
        "excluded": {
            status: sorted(
                item["id"] for item in items if ai_records[item["id"]]["status"] == status
            )
            for status in ("unavailable", "error", "skipped")
        },
        "retries": sum(record.get("retries", 0) for record in ai_records.values()),
        "tokens_total": sum(tokens) if tokens else None,
        "tokens_mean": sum(tokens) / len(tokens) if tokens else None,
        "tokens_items": len(tokens),
        "latency_p50_ms": percentile(latencies, 50),
        "latency_p90_ms": percentile(latencies, 90),
    }
    metrics["policy"] = _system_metrics(
        [
            (
                item,
                _scored(item, policy_choice(rules_results[item["id"]], ai_records[item["id"]])[0]),
            )
            for item in items
        ]
    )
    metrics["agreement"] = agreement(
        [
            (_scored(item, rules_results[item["id"]]["category"]), scored)
            for item, scored in ai_pairs
        ]
    )
    return metrics


def wrong_answers(
    items: Sequence[dict], rules_results: dict[str, dict], ai_records: dict[str, dict] | None
) -> list[dict]:
    """Every item where rules, a completed AI answer or the policy is wrong (lenient)."""
    rows = []
    for item in items:
        acceptable = item["acceptable"]
        rule_category = rules_results[item["id"]]["category"]
        record = ai_records.get(item["id"]) if ai_records else None
        ai_category = record.get("category") if record else None
        wrong = rule_category not in acceptable
        if record is not None:
            if record["status"] in COMPLETE:
                wrong = wrong or ai_category not in acceptable
            wrong = wrong or policy_choice(rules_results[item["id"]], record)[0] not in acceptable
        if wrong:
            rows.append(
                {
                    "id": item["id"],
                    "expected": item["expected_category"],
                    "acceptable": acceptable,
                    "rules": rule_category,
                    "ai": ai_category,
                    "ai_status": record["status"] if record else None,
                    "ai_summary": (record.get("summary") or "") if record else "",
                }
            )
    return rows


def _display_path(path: Path) -> str:
    resolved = path.resolve()
    return resolved.relative_to(ROOT).as_posix() if resolved.is_relative_to(ROOT) else str(resolved)


def dataset_commit(path: Path) -> str:
    def git(*args: str) -> str:
        # A fixed git command with internal arguments and no shell; git from PATH is intended.
        completed = subprocess.run(  # noqa: S603
            ["git", *args],  # noqa: S607
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        return completed.stdout.strip() if completed.returncode == 0 else ""

    relative = _display_path(path)
    if Path(relative).is_absolute():
        return "outside the repository"
    commit = git("log", "-1", "--format=%H", "--", relative)
    status = git("status", "--porcelain", "--", relative)
    if not commit:
        return "not committed"
    return f"{commit} (working copy differs)" if status else commit


# ----------------------------------------------------------------------------- report


def _pct(stats: dict, key: str = "lenient") -> str:
    value = stats[key]
    if value is None:
        return "-"
    return f"{value:.1%} ({stats[f'{key}_correct']}/{stats['n']})"


def _num(value: float | None, digits: int = 2) -> str:
    return "-" if value is None else f"{value:.{digits}f}"


def _table(headers: Sequence[str], rows: Sequence[Sequence[object]]) -> list[str]:
    def cell(value: object) -> str:
        return str(value).replace("|", "\\|").replace("\n", " ")

    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(cell(value) for value in row) + " |" for row in rows]
    return lines + [""]


def _one_line(text: str, limit: int = 110) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _existing_analysis(path: Path) -> str:
    if not path.exists():
        return ""
    text = path.read_text(encoding="utf-8")
    _, found, rest = text.partition(ANALYSIS_HEADING + "\n")
    return rest.strip() if found else ""


def render_report(meta: dict, metrics: dict, wrong: list[dict], previous_analysis: str) -> str:
    systems = [name for name in ("rules", "ai", "policy") if name in metrics]
    labels = {"rules": "Rules", "ai": "AI", "policy": "Policy (AI if verified/weak, else rules)"}
    out = [
        "# AI evaluation: failure categorisation",
        "",
        (
            "_Generated by `python -m scripts.evaluate_analysis`. Everything except the Analysis "
            "section is overwritten on the next run._"
        ),
        "",
        "## Setup",
        "",
        f"- Date: {meta['date']}",
        f"- Mode: {meta['mode']}",
        f"- Model: {meta['model'] or '(AI not run)'}",
        f"- PROMPT_VERSION: {meta['prompt_version']}",
        f"- RULES_VERSION: {meta['rules_version']}",
        f"- Dataset: `{meta['dataset']}` at commit `{meta['dataset_commit']}`",
        (
            f"- Items: {meta['items']} ({meta['real']} real, {meta['curated']} curated; "
            f"{meta['ambiguous']} ambiguous, {meta['items'] - meta['ambiguous']} clear)"
        ),
        (
            "- Real items come from 4 distinct real failures; curated items are AI-drafted and "
            "human-reviewed."
        ),
        (
            "- Correct (lenient) = predicted category is in `acceptable`; strict = equals "
            "`expected_category`. A rejected AI answer counts as wrong for AI."
        ),
        "",
    ]
    if "ai" in metrics:
        details = metrics["ai_details"]
        excluded = details["excluded"]
        out += [
            "## AI run",
            "",
            (
                f"- Gemini calls this run: {meta['run']['calls']} (max {meta['max_calls']}), "
                f"cache hits: {meta['run'].get('cache_hits', 0)}, retries this run: "
                f"{meta['run'].get('retries', 0)}"
            ),
            f"- Excluded from AI metrics: {sum(map(len, excluded.values()))} "
            + "; ".join(
                f"{status} {len(ids)}: {', '.join(ids) or '-'}" for status, ids in excluded.items()
            ),
            "",
        ]

    out += ["## Accuracy", ""]
    out += _table(
        ["System", "Lenient", "Strict", "Real", "Curated", "Ambiguous", "Clear"],
        [
            [
                labels[name],
                _pct(slices["overall"]),
                _pct(slices["overall"], "strict"),
                _pct(slices["real"]),
                _pct(slices["curated"]),
                _pct(slices["ambiguous"]),
                _pct(slices["clear"]),
            ]
            for name in systems
            for slices in [metrics[name]["accuracy"]]
        ],
    )
    out += ["Real/curated/ambiguous/clear columns are lenient accuracy.", ""]

    out += ["## Per-category precision, recall and F1", ""]
    for name in systems:
        scores = metrics[name]["per_category"]
        out += [f"### {labels[name]} — macro F1 {_num(scores['macro_f1'], 3)}", ""]
        out += _table(
            ["Category", "Support", "Predicted", "Precision", "Recall", "F1"],
            [
                [
                    category,
                    values["support"],
                    values["predicted"],
                    _num(values["precision"]),
                    _num(values["recall"]),
                    _num(values["f1"]),
                ]
                for category, values in scores["categories"].items()
            ],
        )

    out += ["## Confusion matrices", "", "Rows: expected (effective). Columns: predicted.", ""]
    short = {category: category.replace("_", " ") for category in CATEGORIES}
    for name in systems:
        matrix = metrics[name]["confusion"]
        columns = [*CATEGORIES, NONE_LABEL]
        out += [f"### {labels[name]}", ""]
        out += _table(
            ["expected \\ predicted", *(short.get(column, column) for column in columns)],
            [
                [category, *(matrix[category][column] or "·" for column in columns)]
                for category in CATEGORIES
            ],
        )

    if "ai" in metrics:
        details = metrics["ai_details"]
        out += ["## AI details", "", "### By validation status", ""]
        out += _table(
            ["Status", "Count", "Lenient", "Strict"],
            [
                [status, stats["n"], _pct(stats), _pct(stats, "strict")]
                for status, stats in details["by_status"].items()
            ],
        )
        out += ["### By model_confidence", ""]
        out += _table(
            ["Confidence", "Count", "Lenient", "Strict"],
            [
                [bucket, stats["n"], _pct(stats), _pct(stats, "strict")]
                for bucket in BUCKETS
                for stats in [details["by_confidence"][bucket]]
            ],
        )
        out += ["### Cost and latency", ""]
        out += _table(
            ["Retries used", "Tokens total", "Tokens mean", "Latency p50 (ms)", "Latency p90 (ms)"],
            [
                [
                    details["retries"],
                    details["tokens_total"] if details["tokens_total"] is not None else "-",
                    _num(details["tokens_mean"], 0),
                    _num(details["latency_p50_ms"], 0),
                    _num(details["latency_p90_ms"], 0),
                ]
            ],
        )
        out += [
            (
                "Tokens and latency cover every completed AI item (including cached answers) and "
                "include the correction call when one was made."
            ),
            "",
        ]
        agree = metrics["agreement"]
        disagree = agree["when_disagree"]
        out += ["## AI vs rules", ""]
        out += _table(
            ["Compared", "Agree", "Accuracy when agree", "Rules when disagree", "AI when disagree"],
            [
                [
                    agree["n"],
                    f"{agree['agree']} ({_num(agree['rate'] and agree['rate'] * 100, 1)}%)",
                    _pct(agree["when_agree"]),
                    _pct(disagree["first"]),
                    _pct(disagree["second"]),
                ]
            ],
        )
        out += ["Only items with a completed, non-rejected AI answer are compared.", ""]

    out += ["## Wrong answers", ""]
    if wrong:
        out += _table(
            ["id", "expected", "rules", "ai", "ai status", "ai summary"],
            [
                [
                    row["id"],
                    "/".join(row["acceptable"]),
                    row["rules"] + ("" if row["rules"] in row["acceptable"] else " ✗"),
                    (row["ai"] or "-")
                    + (
                        " ✗"
                        if row["ai_status"] in COMPLETE and row["ai"] not in row["acceptable"]
                        else ""
                    ),
                    row["ai_status"] or "-",
                    _one_line(row["ai_summary"]),
                ]
                for row in wrong
            ],
        )
    else:
        out += ["None.", ""]
    out += [ANALYSIS_HEADING, ""]
    if previous_analysis:
        out += [previous_analysis, ""]
    return "\n".join(out)


def write_outputs(
    report_path: Path,
    results_path: Path,
    meta: dict,
    metrics: dict,
    items: Sequence[dict],
    rules_results: dict[str, dict],
    ai_records: dict[str, dict] | None,
) -> None:
    wrong = wrong_answers(items, rules_results, ai_records)
    per_item = []
    for item in items:
        row = {
            "id": item["id"],
            "origin": item["origin"],
            "ambiguous": item["ambiguous"],
            "expected": item["expected_category"],
            "acceptable": item["acceptable"],
            "rules": rules_results[item["id"]],
            "ai": ai_records.get(item["id"]) if ai_records else None,
        }
        if ai_records is not None:
            category, source = policy_choice(rules_results[item["id"]], ai_records[item["id"]])
            row["policy"] = {"category": category, "source": source}
        per_item.append(row)
    results_path.parent.mkdir(parents=True, exist_ok=True)
    results_path.write_text(
        json.dumps({"meta": meta, "metrics": metrics, "items": per_item}, indent=2) + "\n",
        encoding="utf-8",
    )
    report_path.parent.mkdir(parents=True, exist_ok=True)
    previous = _existing_analysis(report_path)
    report_path.write_text(
        render_report(meta, metrics, wrong, previous) + "\n", encoding="utf-8", newline="\n"
    )


def main(
    argv: list[str] | None = None,
    *,
    client_factory: Callable[[], Client | None] = get_ai_client,
    sleep: Callable[[float], None] = time.sleep,
) -> dict:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("rules", "ai", "both"), default="both")
    parser.add_argument("--delay", type=float, default=5.0, help="Seconds between AI calls")
    parser.add_argument("--max-calls", type=int, default=70, help="Maximum Gemini requests")
    parser.add_argument("--refresh", action="store_true", help="Ignore cached AI answers")
    parser.add_argument("--dataset", type=Path, default=eval_dataset_report.DATASET)
    parser.add_argument("--report", type=Path, default=REPORT)
    parser.add_argument("--results", type=Path, default=RESULTS)
    parser.add_argument("--cache-dir", type=Path, default=RESULTS_DIR)
    args = parser.parse_args(argv)
    if args.max_calls < 0 or args.delay < 0:
        parser.error("--max-calls and --delay must not be negative")

    document = eval_dataset_report.load(args.dataset)
    if eval_dataset_report.validate(document):
        parser.exit(1, "Dataset is invalid; run scripts.eval_dataset_report\n")
    items = document["items"]

    settings = get_settings()
    client = None
    if args.mode != "rules":
        if not settings.AI_ENABLED:
            parser.exit(
                1, "AI is disabled. Set AI_ENABLED=true, GEMINI_API_KEY and GEMINI_MODEL.\n"
            )
        try:
            client = client_factory()
        except AIConfigError as exc:
            parser.exit(1, f"AI configuration invalid: {exc}\n")
        if client is None:
            parser.exit(1, "AI client unavailable; check AI_ENABLED.\n")

    rules_results = run_rules(items)
    ai_records = None
    run_stats: dict = {"calls": 0}
    if client is not None:
        cache_file = cache_path(client.model, prompt.PROMPT_VERSION, args.cache_dir)
        try:
            ai_records, run_stats = run_ai(
                items,
                client,
                cache_file=cache_file,
                max_calls=args.max_calls,
                delay=args.delay,
                refresh=args.refresh,
                sleep=sleep,
                log=lambda message: print(message, file=sys.stderr),
            )
        except AIConfigError as exc:
            parser.exit(1, f"AI configuration invalid: {exc} (cached answers were kept)\n")

    metrics = compute_metrics(items, rules_results, ai_records)
    meta = {
        "date": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
        "mode": args.mode,
        "model": client.model if client else None,
        "prompt_version": prompt.PROMPT_VERSION,
        "rules_version": rules.RULES_VERSION,
        "dataset": _display_path(args.dataset),
        "dataset_commit": dataset_commit(args.dataset),
        "items": len(items),
        "real": sum(item["origin"] == "real" for item in items),
        "curated": sum(item["origin"] == "curated" for item in items),
        "ambiguous": sum(item["ambiguous"] for item in items),
        "max_calls": args.max_calls,
        "run": run_stats,
    }
    write_outputs(args.report, args.results, meta, metrics, items, rules_results, ai_records)
    for name in ("rules", "ai", "policy"):
        if name in metrics:
            overall = metrics[name]["accuracy"]["overall"]
            print(f"{name:>6}: lenient {_pct(overall)}  strict {_pct(overall, 'strict')}")
    print(f"Wrote {args.report} and {args.results}")
    return metrics


if __name__ == "__main__":
    main()
