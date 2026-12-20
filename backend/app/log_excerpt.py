"""Extract the useful part of a GitHub Actions job log. Pure functions only."""

import re
from collections.abc import Callable
from dataclasses import dataclass, field

_TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z ?")
_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|[@-Z\\-_])")
_STEP_GROUP = "##[group]Run "
_PYTEST_STATUS = re.compile(r"\s(?:FAILED|ERROR)\s+\[\s*\d+%\]")
_ERROR_WORD = re.compile(r"(?:Error|Exception)\b")
_LINE_STARTS = ("FAILED ", "ERROR ", "ERROR:", "E   ", "##[error]")
# Room for up to three "[N lines omitted]" markers in a rendered excerpt.
_MARKER_RESERVE = 120


@dataclass
class Excerpt:
    """Selected lines with their 1-based numbers in clean_log() output.

    start_line and end_line are the first and last line numbers kept (0 when empty).
    """

    lines: list[tuple[int, str]] = field(default_factory=list)
    start_line: int = 0
    end_line: int = 0
    total_lines: int = 0
    truncated: bool = False
    step_found: bool = False


def _split(text: str) -> list[str]:
    if not text:
        return []
    text = text.removeprefix("\ufeff").replace("\r\n", "\n")
    lines = text.split("\n")
    if text.endswith("\n"):
        lines.pop()
    return lines


def _clean_line(line: str) -> str:
    # Neither pattern can span a newline, so cleaning line by line matches whole-text cleaning.
    if "\x1b" in line:
        line = _ANSI.sub("", line)
    match = _TIMESTAMP.match(line)
    return line[match.end() :] if match else line


def clean_log(text: str) -> list[str]:
    """Return log lines without timestamps or colour codes, one entry per original line."""
    return [_clean_line(line) for line in _split(text)]


def _step_key(name: str) -> str:
    name = " ".join(name.split()).removesuffix("...").removesuffix("…").strip()
    return name.removeprefix("Run ").strip().casefold()


def _step_starts(lines: list[str], clean: Callable[[str], str]) -> list[tuple[int, str]]:
    return [
        (number, header)
        for number, line in enumerate(lines, 1)
        if _STEP_GROUP in line and (header := clean(line)).startswith(_STEP_GROUP)
    ]


def _match_section(
    starts: list[tuple[int, str]], total: int, step_name: str | None
) -> tuple[int, int] | None:
    if not step_name or not (wanted := _step_key(step_name)):
        return None
    exact = prefix = None
    for index, (start, header) in enumerate(starts):
        candidate = _step_key(header.removeprefix("##[group]"))
        if not candidate:
            continue
        end = starts[index + 1][0] - 1 if index + 1 < len(starts) else total
        if candidate == wanted:
            exact = (start, end)
        elif candidate.startswith(wanted) or wanted.startswith(candidate):
            prefix = (start, end)
    return exact or prefix


def find_step_section(lines: list[str], step_name: str | None) -> tuple[int, int] | None:
    """Return the 1-based (start, end) lines of the step's section, or None.

    Names match after dropping a leading "Run " when either is a prefix of the other,
    which covers GitHub truncating long names. Repeated names pick the last section,
    because steps after a failure usually do not run.
    """
    return _match_section(_step_starts(lines, lambda line: line), len(lines), step_name)


def _may_be_interesting(raw: str) -> bool:
    """Cheap test on an uncleaned line; only candidates are cleaned and checked properly."""
    return (
        "Error" in raw
        or "Exception" in raw
        or "FAILED" in raw
        or "ERROR" in raw
        or "E   " in raw
        or "##[error]" in raw
        or "Traceback" in raw
    )


def _is_interesting(line: str) -> bool:
    if line.startswith(_LINE_STARTS) or "Traceback (most recent call last)" in line:
        return True
    # Cheap substring checks first: these logs can have hundreds of thousands of lines.
    if ("FAILED" in line or "ERROR" in line) and _PYTEST_STATUS.search(line):
        return True
    return ("Error" in line or "Exception" in line) and _ERROR_WORD.search(line) is not None


def _rendered_entry(number: int, text: str) -> str:
    return f"{number:>5} | {text}"


def _take(entries, budget: int) -> list[tuple[int, str]]:
    """Keep entries in order until their rendered size reaches the budget."""
    kept, used = [], 0
    for number, text in entries:
        cost = len(_rendered_entry(number, text)) + 1
        if used + cost > budget:
            # Cut a single oversized line rather than returning nothing.
            room = budget - used - len(_rendered_entry(number, "")) - 1
            if not kept and room > 0:
                kept.append((number, text[:room]))
            break
        kept.append((number, text))
        used += cost
    return kept


def _truncate(entries: list[tuple[int, str]], max_chars: int) -> list[tuple[int, str]]:
    budget = max(max_chars - _MARKER_RESERVE, 0)
    head = _take(entries, budget // 2)
    used = sum(len(_rendered_entry(number, text)) + 1 for number, text in head)
    tail = _take(reversed(entries[len(head) :]), budget - used)
    return head + tail[::-1]


def _render_entries(entries: list[tuple[int, str]]) -> str:
    output, previous = [], None
    for number, text in entries:
        if previous is not None and number > previous + 1:
            output.append(f"  ... | [{number - previous - 1} lines omitted]")
        output.append(_rendered_entry(number, text))
        previous = number
    return "\n".join(output)


def render(excerpt: Excerpt) -> str:
    return _render_entries(excerpt.lines)


def extract_failure_excerpt(
    text: str,
    failed_step: str | None = None,
    context_before: int = 40,
    tail: int = 80,
    max_chars: int = 12000,
) -> Excerpt:
    # Clean only the lines that are inspected or kept; logs can be very large.
    raw = _split(text)
    section = _match_section(_step_starts(raw, _clean_line), len(raw), failed_step)
    start, end = section or (1, len(raw))
    if end < start:
        return Excerpt(total_lines=len(raw), step_found=section is not None)

    # Skip the step's echoed command and environment so they cannot match first.
    search_from = start
    if section is not None:
        search_from = next(
            (
                n + 1
                for n in range(start, end + 1)
                if "##[endgroup]" in raw[n - 1]
                and _clean_line(raw[n - 1]).startswith("##[endgroup]")
            ),
            start,
        )
    first = next(
        (
            n
            for n in range(search_from, end + 1)
            if _may_be_interesting(raw[n - 1]) and _is_interesting(_clean_line(raw[n - 1]))
        ),
        None,
    )

    tail_start = max(start, end - tail + 1)
    keep = set(range(tail_start, end + 1))
    if first is not None:
        keep.update(range(max(start, first - context_before), first + 1))
    entries = [(number, _clean_line(raw[number - 1])) for number in sorted(keep)]

    truncated = len(_render_entries(entries)) > max_chars
    if truncated:
        entries = _truncate(entries, max_chars)
    return Excerpt(
        lines=entries,
        start_line=entries[0][0] if entries else 0,
        end_line=entries[-1][0] if entries else 0,
        total_lines=len(raw),
        truncated=truncated,
        step_found=section is not None,
    )
