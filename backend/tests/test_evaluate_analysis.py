"""Evaluation metrics and runner. Offline only: FakeAIClient, temporary files, no sleeping."""

import json

import pytest

from app.ai.client import AIConfigError, AIUnavailable, FakeAIClient
from app.ai.schema import AnalysisOut
from app.config import get_settings
from scripts import eval_dataset_report
from scripts import evaluate_analysis as evaluation
from scripts.eval_metrics import (
    NONE_LABEL,
    Scored,
    accuracy,
    accuracy_by_bucket,
    agreement,
    confidence_bucket,
    confusion_matrix,
    per_category,
    percentile,
)

# Lenient rules accuracy on failures_v1.json must not drop below this. It starts at 0.0;
# after the first real run, raise it deliberately to the measured value.
RULES_BASELINE = 0.86

TIMEOUT_LINE = "E   Failed: Timeout (>2.0s) from pytest-timeout."


def answer(category="timeout", line=1, confidence=0.9) -> AnalysisOut:
    return AnalysisOut(
        category=category,
        summary="The test exceeded its time limit",
        likely_cause="A slow call",
        next_step="Find the slow call",
        evidence_lines=[line],
        confidence=confidence,
    )


def make_item(item_id, expected="timeout", acceptable=None, origin="curated", ambiguous=False):
    return {
        "id": item_id,
        "origin": origin,
        "excerpt_source": "junit",
        "test_name": "tests.test_api::test_responds",
        "error_message": TIMEOUT_LINE[4:],
        "excerpt": [TIMEOUT_LINE, "tests/test_api.py:9: Failed"],
        "flaky_state": None,
        "expected_category": expected,
        "acceptable": acceptable or [expected],
        "ambiguous": ambiguous,
        "note": "test item",
    }


class Sleeps(list):
    def __call__(self, seconds):
        self.append(seconds)


def run(items, client, tmp_path, **options):
    options.setdefault("delay", 0)
    options.setdefault("sleep", Sleeps())
    return evaluation.run_ai(items, client, cache_file=tmp_path / "cache.json", **options)


# ----------------------------------------------------------------------------- metrics


ROWS = [
    Scored("a", ("a",), "a"),
    Scored("a", ("a", "b"), "b"),
    Scored("b", ("b",), "a"),
    Scored("b", ("b",), None),
]


def test_accuracy_lenient_and_strict():
    result = accuracy(ROWS)
    assert (result["n"], result["lenient_correct"], result["strict_correct"]) == (4, 2, 1)
    assert (result["lenient"], result["strict"]) == (0.5, 0.25)
    assert accuracy([])["lenient"] is None


def test_precision_recall_f1_and_macro():
    scores = per_category(ROWS, ["a", "b", "c"])
    a, b, c = (scores["categories"][key] for key in "abc")
    # Row 2 counts as "b" (an acceptable prediction); rows 3 and 4 stay "b".
    assert (a["support"], a["predicted"], a["tp"]) == (1, 2, 1)
    assert (a["precision"], a["recall"]) == (0.5, 1.0) and a["f1"] == pytest.approx(2 / 3)
    assert (b["support"], b["predicted"], b["tp"]) == (3, 1, 1)
    assert (b["precision"], b["recall"], b["f1"]) == (1.0, pytest.approx(1 / 3), 0.5)
    assert c["precision"] is c["recall"] is None and c["f1"] == 0.0
    # "c" never occurs, so it is left out of the macro average.
    assert scores["macro_f1"] == pytest.approx((2 / 3 + 0.5) / 2)


def test_confusion_matrix_uses_effective_label_and_none_column():
    matrix = confusion_matrix(ROWS, ["a", "b"])
    assert matrix == {
        "a": {"a": 1, "b": 0, NONE_LABEL: 0},
        "b": {"a": 1, "b": 1, NONE_LABEL: 1},
    }


def test_confidence_buckets():
    assert [confidence_bucket(value) for value in (0.0, 0.69, 0.7, 0.89, 0.9, 1.0)] == [
        "<0.7",
        "<0.7",
        "0.7-0.9",
        "0.7-0.9",
        ">=0.9",
        ">=0.9",
    ]
    buckets = accuracy_by_bucket(
        [(ROWS[0], 0.95), (ROWS[2], 0.95), (ROWS[1], 0.5), (ROWS[3], None)]
    )
    assert buckets[">=0.9"]["lenient"] == 0.5 and buckets["<0.7"]["lenient"] == 1.0
    assert buckets["0.7-0.9"]["n"] == 0


def test_agreement_splits_agree_and_disagree():
    pairs = [
        (Scored("a", ("a",), "a"), Scored("a", ("a",), "a")),
        (Scored("b", ("b",), "a"), Scored("b", ("b",), "b")),
        (Scored("b", ("b",), "b"), Scored("b", ("b",), None)),
    ]
    result = agreement(pairs)
    assert (result["n"], result["agree"], result["rate"]) == (2, 1, 0.5)
    assert result["when_agree"]["lenient"] == 1.0
    assert result["when_disagree"]["first"]["lenient"] == 0.0
    assert result["when_disagree"]["second"]["lenient"] == 1.0


def test_percentile_interpolates():
    assert percentile([4, 1, 3, 2], 50) == 2.5
    assert percentile([1, 2, 3, 4], 90) == pytest.approx(3.7)
    assert percentile([7], 90) == 7 and percentile([], 50) is None


# ----------------------------------------------------------------------------- runner


def test_cache_avoids_repeat_calls_and_refresh_ignores_it(tmp_path):
    items = [make_item("cur-a"), make_item("cur-b")]
    sleeps = Sleeps()
    fake = FakeAIClient(analysis=answer())
    records, stats = run(items, fake, tmp_path, delay=5, sleep=sleeps)
    assert fake.calls == stats["calls"] == 2 and sleeps == [5]
    assert {record["status"] for record in records.values()} == {"verified"}
    cache = json.loads((tmp_path / "cache.json").read_text(encoding="utf-8"))
    assert set(cache) == {"cur-a", "cur-b"} and cache["cur-a"]["category"] == "timeout"

    forbidden = FakeAIClient(error=AssertionError("must not call Gemini"))
    records, stats = run(items, forbidden, tmp_path)
    assert forbidden.calls == stats["calls"] == 0 and stats["cache_hits"] == 2
    assert all(record["cached"] for record in records.values())

    again = FakeAIClient(analysis=answer())
    records, stats = run(items, again, tmp_path, refresh=True)
    assert again.calls == 2 and not any(record["cached"] for record in records.values())


def test_cache_path_is_per_model_and_prompt_version(tmp_path):
    path = evaluation.cache_path("models/gemini 2.5", "v2", tmp_path)
    assert path == tmp_path / "eval_cache_models-gemini-2.5_v2.json"


def test_unavailable_items_retry_with_backoff_then_are_excluded(tmp_path):
    items = [make_item("cur-down"), make_item("cur-up")]
    responses = [AIUnavailable("HTTP 503")] * 4 + [answer()]
    sleeps = Sleeps()
    fake = FakeAIClient(responses=responses)
    records, stats = run(items, fake, tmp_path, sleep=sleeps)
    assert sleeps == [10, 30, 60] and fake.calls == 5 and stats["retries"] == 3
    assert records["cur-down"]["status"] == "unavailable"
    assert "cur-down" not in json.loads((tmp_path / "cache.json").read_text(encoding="utf-8"))

    rules_results = evaluation.run_rules(items)
    metrics = evaluation.compute_metrics(items, rules_results, records)
    assert metrics["ai_details"]["excluded"]["unavailable"] == ["cur-down"]
    assert metrics["ai"]["accuracy"]["overall"]["n"] == 1
    assert metrics["policy"]["accuracy"]["overall"]["n"] == 2


def test_temporary_error_recovers_on_retry(tmp_path):
    sleeps = Sleeps()
    fake = FakeAIClient(responses=[AIUnavailable("HTTP 429"), answer()])
    records, _ = run([make_item("cur-a")], fake, tmp_path, sleep=sleeps)
    assert records["cur-a"]["status"] == "verified" and records["cur-a"]["retries"] == 1
    assert sleeps == [10]


def test_rejected_answer_counts_wrong_for_ai_and_policy_uses_rules(tmp_path):
    items = [make_item("cur-a")]
    fake = FakeAIClient(analysis=answer(line=999))
    records, _ = run(items, fake, tmp_path)
    assert records["cur-a"]["status"] == "rejected" and records["cur-a"]["category"] is None
    assert fake.calls == 2  # the single correction attempt
    rules_results = evaluation.run_rules(items)
    metrics = evaluation.compute_metrics(items, rules_results, records)
    assert metrics["ai"]["accuracy"]["overall"]["lenient"] == 0.0
    assert metrics["ai_details"]["by_status"]["rejected"]["n"] == 1
    assert evaluation.policy_choice(rules_results["cur-a"], records["cur-a"]) == (
        rules_results["cur-a"]["category"],
        "rules",
    )
    (wrong,) = evaluation.wrong_answers(items, rules_results, records)
    assert (wrong["id"], wrong["ai_status"]) == ("cur-a", "rejected")


def test_max_calls_is_respected(tmp_path):
    items = [make_item("cur-a"), make_item("cur-b"), make_item("cur-c")]
    fake = FakeAIClient(analysis=answer())
    records, stats = run(items, fake, tmp_path, max_calls=2)
    assert fake.calls == stats["calls"] == 2
    assert [records[item["id"]]["status"] for item in items] == ["verified", "verified", "skipped"]


def test_last_call_gets_no_correction(tmp_path):
    fake = FakeAIClient(analysis=answer(line=999))
    records, stats = run([make_item("cur-a")], fake, tmp_path, max_calls=1)
    assert stats["calls"] == fake.calls == 1
    assert (records["cur-a"]["status"], records["cur-a"]["attempts"]) == ("rejected", 1)


def test_config_error_aborts_and_keeps_earlier_cache(tmp_path):
    items = [make_item("cur-a"), make_item("cur-b")]
    fake = FakeAIClient(responses=[answer(), AIConfigError("bad key")])
    with pytest.raises(AIConfigError):
        run(items, fake, tmp_path)
    assert set(json.loads((tmp_path / "cache.json").read_text(encoding="utf-8"))) == {"cur-a"}


def test_policy_prefers_usable_ai():
    rules_result = {"category": "unknown"}
    for status, expected in (("verified", "ai"), ("weak", "ai"), ("rejected", "rules")):
        record = {"status": status, "category": "timeout" if status != "rejected" else None}
        assert evaluation.policy_choice(rules_result, record)[1] == expected
    assert evaluation.policy_choice(rules_result, {"status": "unavailable"}) == ("unknown", "rules")


# ----------------------------------------------------------------------------- dataset and CLI


def test_rules_regression_on_dataset():
    items = eval_dataset_report.load()["items"]
    metrics = evaluation.compute_metrics(items, evaluation.run_rules(items), None)
    overall = metrics["rules"]["accuracy"]["overall"]
    assert overall["n"] == len(items)
    assert overall["lenient"] >= RULES_BASELINE


def test_ai_mode_refuses_when_disabled(monkeypatch, tmp_path):
    monkeypatch.setattr(get_settings(), "AI_ENABLED", False)

    def factory():
        raise AssertionError("no client may be created")

    with pytest.raises(SystemExit):
        evaluation.main(["--mode", "both", "--cache-dir", str(tmp_path)], client_factory=factory)


def test_cli_writes_report_and_results_and_keeps_analysis(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(get_settings(), "AI_ENABLED", True)
    report, results = tmp_path / "ai-evaluation.md", tmp_path / "eval_results.json"
    report.write_text("# old\n\n## Analysis\n\nMy notes stay.\n", encoding="utf-8")
    args = ["--report", str(report), "--results", str(results), "--cache-dir", str(tmp_path)]
    fake = FakeAIClient(analysis=answer(), model="offline-model")
    evaluation.main([*args, "--max-calls", "3"], client_factory=lambda: fake, sleep=Sleeps())
    assert fake.calls == 3
    text = report.read_text(encoding="utf-8")
    for heading in (
        "## Setup",
        "## AI run",
        "## Accuracy",
        "### Policy (AI if verified/weak, else rules)",
        "## Confusion matrices",
        "### By model_confidence",
        "## AI vs rules",
        "## Wrong answers",
    ):
        assert heading in text
    assert "- Model: offline-model" in text and "skipped 47" in text
    assert text.rstrip().endswith("## Analysis\n\nMy notes stay.")
    data = json.loads(results.read_text(encoding="utf-8"))
    assert len(data["items"]) == 50 and data["meta"]["prompt_version"] == "v2"
    assert data["meta"]["rules_version"] == "r1"
    assert (tmp_path / "eval_cache_offline-model_v2.json").exists()

    evaluation.main(["--mode", "rules", *args])
    rules_only = report.read_text(encoding="utf-8")
    assert "## AI run" not in rules_only and "My notes stay." in rules_only
    assert "rules: lenient" in capsys.readouterr().out
