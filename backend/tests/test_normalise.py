import hashlib
import json
import re
import uuid
from pathlib import Path

import pytest

from app.junit_parser import parse_junit
from app.log_excerpt import extract_failure_excerpt
from app.normalise import build_signature, normalise_line
from tests.perf import best_of

FIXTURES = Path(__file__).parent / "fixtures"
LOG_INDEX = json.loads((FIXTURES / "logs" / "index.json").read_text(encoding="utf-8"))
COMMIT = hashlib.sha1(b"commit").hexdigest()
DIGEST = hashlib.sha256(b"artifact").hexdigest()
RUN_UUID = str(uuid.UUID(int=0x73A076423B284A548C69FBE352912CAF))


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("2026-12-18T12:25:44.1234567Z started", "<TS> started"),
        ("2026-12-18 12:25:44,960 INFO ready", "<TS> INFO ready"),
        (f"git-credentials-{RUN_UUID}.config", "git-credentials-<UUID>.config"),
        ("<Cart object at 0x7e5a36d1ac90>", "<Cart object at <ADDR>>"),
        (f"Download action (SHA:{COMMIT})", "Download action (SHA:<SHA>)"),
        (f"sha256:{DIGEST}", "sha256:<SHA>"),
        (
            "/home/runner/work/testpulse-demo/testpulse-demo/tests/test_money.py:1: in <module>",
            "tests/test_money.py:<N>: in <module>",
        ),
        (
            "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/importlib/__init__.py:90:",
            "<PYTHON>/lib/python3.12/importlib/__init__.py:<N>:",
        ),
        (
            r"C:\Users\hp\Projects\testpulse-demo\tests\test_cart.py:31: AssertionError",
            "tests/test_cart.py:<N>: AssertionError",
        ),
        ("assert 4.5 == 6", "assert <N> == <N>"),
        ("collected -3 items in   0.25 seconds", "collected <N> items in <N> seconds"),
        ("exit code 1.", "exit code <N>."),
    ],
)
def test_normalise_line(line, expected):
    assert normalise_line(line) == expected


@pytest.mark.parametrize(
    "line",
    [
        "test_out_of_range_discount_raises_value_error",
        "test_x1",
        "sha256",
        "py3",
        "platform linux -- Python 3.12.16, pytest-9.2.0",
        "Failed: Timeout (>2.0s) from pytest-timeout.",
        r"assert 'a\nb' == 'a'",
        r"git config --unset x \/home\/runner\/work\/_temp\/creds.config",
    ],
)
def test_identifiers_versions_and_escapes_are_kept(line):
    assert normalise_line(line) == line


def test_laptop_and_ci_lines_match():
    laptop = r"E        +    where total = <shop.cart.Cart object at 0x000001A4B47CAD80>.total"
    ci = "E        +    where total = <shop.cart.Cart object at 0x7e5a36d1ac90>.total"
    assert normalise_line(laptop) == normalise_line(ci)
    assert normalise_line(r"tests\test_cart.py:31: AssertionError") == normalise_line(
        "tests/test_cart.py:31: AssertionError"
    )


def junit_message(filename: str, test_name: str) -> str:
    cases = parse_junit((FIXTURES / "junit" / filename).read_bytes())
    return next(case.failure_message for case in cases if case.name == test_name)


def test_same_failure_in_two_runs_has_one_signature():
    flaky_main = build_signature(
        junit_message("main_flaky_failed.xml", "test_inventory_sync_is_flaky")
    )
    flaky_other = build_signature(
        junit_message("assertion_bug.xml", "test_inventory_sync_is_flaky")
    )
    discount = build_signature(
        junit_message("assertion_bug.xml", "test_discount_can_be_changed_or_cleared")
    )
    assert flaky_main == flaky_other
    assert flaky_main == "Failed: Simulated inventory sync timeout\ntests/test_flaky.py:<N>: Failed"
    assert discount != flaky_main
    assert discount.splitlines()[0] == "assert <N> == <N>"


def log_signature(name: str) -> str:
    text = (FIXTURES / "logs" / name).read_text(encoding="utf-8")
    excerpt = extract_failure_excerpt(text, LOG_INDEX[name]["failed_step"])
    return build_signature("\n".join(line for _, line in excerpt.lines))


def test_assertion_log_signature():
    signature = log_signature("assertion_bug.log")
    assert "assert <N> == <N>" in signature
    assert "Simulated inventory sync timeout" in signature
    assert "0x" not in signature
    assert not re.search(r"\d{4}-\d{2}-\d{2}T", signature)
    assert not re.search(r"\b[0-9a-f]{40}\b", signature)


def test_missing_dependency_log_signature():
    signature = log_signature("missing_dependency.log")
    assert "ModuleNotFoundError: No module named 'babel'" in signature
    assert "<PYTHON>" not in signature


def test_timeout_log_signature():
    signature = log_signature("timeout.log")
    assert "Timeout" in signature
    assert "tests/test_inventory_api.py" in signature
    assert "site-packages" not in signature


@pytest.mark.parametrize(
    "name", ["assertion_bug.log", "flaky_main.log", "missing_dependency.log", "timeout.log"]
)
def test_signatures_drop_generic_noise(name):
    signature = log_signature(name)
    assert "Process completed with exit code" not in signature
    assert "PASSED" not in signature
    assert "short test summary info" not in signature
    assert "generated xml file" not in signature


def test_log_and_junit_signatures_agree():
    assert log_signature("flaky_main.log") == build_signature(
        junit_message("main_flaky_failed.xml", "test_inventory_sync_is_flaky")
    )


def test_only_repository_frames_are_kept():
    traceback = [
        'File "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site.py", line 1, in a',
        'File "/venv/lib/python3.12/site-packages/requests/api.py", line 2, in b',
        'File "<frozen importlib._bootstrap>", line 3, in c',
        'File "/usr/lib/python3.12/json/decoder.py", line 4, in d',
        'File "/home/runner/work/shop/shop/app/one.py", line 5, in e',
        'File "/home/runner/work/shop/shop/app/two.py", line 6, in f',
        'File "/home/runner/work/shop/shop/app/three.py", line 7, in g',
        'File "/home/runner/work/shop/shop/app/four.py", line 8, in h',
        "ValueError: bad input 42",
    ]
    assert build_signature("\n".join(traceback)).splitlines() == [
        'File "app/two.py", line <N>, in f',
        'File "app/three.py", line <N>, in g',
        'File "app/four.py", line <N>, in h',
        "ValueError: bad input <N>",
    ]


def test_fallback_and_cap():
    assert build_signature("something odd happened\nexit code 7") == (
        "something odd happened\nexit code <N>"
    )
    long_text = "\n".join(f"E   assert {index} == line_{index}_x" * 5 for index in range(500))
    signature = build_signature(long_text, max_chars=300)
    assert 0 < len(signature) <= 300


@pytest.mark.parametrize(
    "text",
    [
        junit_message("assertion_bug.xml", "test_discount_can_be_changed_or_cleared"),
        junit_message("missing_dependency.xml", "tests.test_money"),
        "something odd happened\nexit code 7",
    ],
)
def test_idempotent(text):
    signature = build_signature(text)
    assert build_signature(signature) == signature
    for line in text.splitlines():
        once = normalise_line(line)
        assert normalise_line(once) == once


@pytest.mark.parametrize("text", ["", "   ", "\n\n"])
def test_empty_input(text):
    assert normalise_line(text) == ""
    assert build_signature(text) == ""


@pytest.mark.perf
def test_normalising_many_lines_is_fast():
    lines = [
        f"2026-12-18T12:25:44.1234567Z tests/test_cart.py:{index}: AssertionError at "
        f"0x7e5a36d1ac90 {COMMIT} value {index}.5"
        for index in range(10_000)
    ]
    runs = []
    elapsed = best_of(lambda: runs.append([normalise_line(line) for line in lines]))
    # Best of 3 is typically 0.08-0.34 s (idle vs busy laptop); 1.5 s is about 4x the busy
    # time, while catastrophic regex backtracking would take many seconds.
    assert elapsed < 1.5
    assert len(set(runs[-1])) == 1
