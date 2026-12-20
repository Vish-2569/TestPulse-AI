import json
from pathlib import Path

import pytest

from app.log_excerpt import clean_log, extract_failure_excerpt, find_step_section, render
from tests.perf import best_of

LOGS = Path(__file__).parent / "fixtures" / "logs"
INDEX = json.loads((LOGS / "index.json").read_text(encoding="utf-8"))
PYTEST_STEP = "Run pytest -v --junitxml=test-results/junit.xml"


def read(name: str) -> str:
    return (LOGS / name).read_text(encoding="utf-8")


def excerpt_text(name: str) -> str:
    excerpt = extract_failure_excerpt(read(name), INDEX[name]["failed_step"])
    assert excerpt.step_found
    return render(excerpt)


def test_clean_log_strips_timestamps_and_colours():
    raw = read("flaky_main.log")
    lines = clean_log(raw)
    assert len(lines) == raw.count("\n")
    assert not any("\x1b" in line for line in lines)
    assert lines[0] == "Current runner version: '2.338.2'"
    assert lines[1] == "##[group]Runner Image Provisioner"
    synthetic = (
        "2026-12-18T12:25:44.1234567Z \x1b[36;1mpytest -v\x1b[0m\n\n2026-12-18T12:25:45Z done"
    )
    assert clean_log(synthetic) == ["pytest -v", "", "done"]
    assert clean_log("") == []


def test_flaky_failure_stays_inside_the_pytest_step():
    text = excerpt_text("flaky_main.log")
    assert "Simulated inventory sync timeout" in text
    assert "FAILED tests/test_flaky.py" in text
    assert "Successfully installed" not in text
    assert "##[group]Run pytest" in text


def test_timeout():
    text = excerpt_text("timeout.log")
    assert "Timeout" in text
    assert "test_inventory_api_responds" in text


def test_missing_dependency():
    text = excerpt_text("missing_dependency.log")
    assert "ModuleNotFoundError" in text
    assert "babel" in text


def test_assertion_bug_keeps_both_failures():
    text = excerpt_text("assertion_bug.log")
    assert "assert 4.5 == 6" in text
    assert "Simulated inventory sync timeout" in text


def test_line_numbers_point_at_clean_log_lines():
    raw = read("assertion_bug.log")
    lines = clean_log(raw)
    excerpt = extract_failure_excerpt(raw, INDEX["assertion_bug.log"]["failed_step"])
    number, text = next(entry for entry in excerpt.lines if "assert 4.5 == 6" in entry[1])
    assert lines[number - 1] == text
    assert all(lines[n - 1] == line for n, line in excerpt.lines)
    assert excerpt.total_lines == len(lines)


def test_unknown_step_falls_back_to_whole_log():
    excerpt = extract_failure_excerpt(read("flaky_main.log"), "Run a step that never ran")
    assert not excerpt.step_found
    assert "Simulated inventory sync timeout" in render(excerpt)
    assert excerpt.end_line == excerpt.total_lines


def test_successful_log_returns_tail():
    excerpt = extract_failure_excerpt(read("success_main.log"), None)
    assert not excerpt.step_found
    assert len(excerpt.lines) == 80
    assert excerpt.end_line == excerpt.total_lines
    assert excerpt.start_line == excerpt.total_lines - 79
    assert not excerpt.truncated


@pytest.mark.perf
def test_huge_log_is_truncated_quickly():
    stamp = "2026-12-18T12:25:44.1234567Z "
    filler = [f"{stamp}\x1b[32m{'x' * 100} {index}\x1b[0m" for index in range(200_000)]
    filler[0] = f"{stamp}##[group]{PYTEST_STEP}"
    filler[1] = f"{stamp}##[endgroup]"
    filler[100_000] = f"{stamp}E   AssertionError: boom"
    filler[-1] = f"{stamp}##[error]Process completed with exit code 1."
    text = "\n".join(filler)

    runs = []

    def extract_and_render() -> None:
        excerpt = extract_failure_excerpt(text, PYTEST_STEP)
        runs.append((excerpt, render(excerpt)))

    elapsed = best_of(extract_and_render)
    # Best of 3 is typically about 0.3 s for this 200,000-line log; 1.5 s is about 4x that,
    # while cleaning every line with whole-text regexes took over 2 s.
    assert elapsed < 1.5
    excerpt, rendered = runs[-1]
    assert excerpt.step_found and excerpt.truncated
    assert len(rendered) <= 12000
    assert "E   AssertionError: boom" in rendered
    assert "##[error]Process completed with exit code 1." in rendered
    assert excerpt.total_lines == 200_000


@pytest.mark.parametrize("name", sorted(INDEX))
def test_crlf_matches_lf(name):
    lf = read(name)
    crlf = lf.replace("\n", "\r\n")
    step = INDEX[name]["failed_step"]
    assert clean_log(crlf) == clean_log(lf)
    assert extract_failure_excerpt(crlf, step) == extract_failure_excerpt(lf, step)


def test_render_marks_gaps():
    lines = [f"##[group]{PYTEST_STEP}", "##[endgroup]"]
    lines += [f"output {number}" for number in range(3, 301)]
    lines[99] = "E   AssertionError: boom"
    excerpt = extract_failure_excerpt("\n".join(lines), PYTEST_STEP, context_before=5, tail=80)
    rendered = render(excerpt).splitlines()
    assert [number for number, _ in excerpt.lines][:7] == [95, 96, 97, 98, 99, 100, 221]
    assert rendered.count("  ... | [120 lines omitted]") == 1
    assert rendered[5] == "  100 | E   AssertionError: boom"
    assert rendered[6] == "  ... | [120 lines omitted]"


def test_step_matching_rules():
    lines = clean_log(read("flaky_main.log"))
    pytest_section = find_step_section(lines, PYTEST_STEP)
    assert pytest_section == (169, 214)
    assert find_step_section(lines, "pytest -v --junitxml=test-results/junit.xml") == pytest_section
    assert find_step_section(lines, "Run pytest -v") == pytest_section
    assert find_step_section(lines, f"{PYTEST_STEP} --maxfail=1") == pytest_section
    # Nested groups such as "Fetching the repository" stay inside the checkout step.
    assert find_step_section(lines, "Run actions/checkout@v7") == (35, 122)
    assert find_step_section(lines, "Runner Image Provisioner") is None
    assert find_step_section(lines, None) is None
