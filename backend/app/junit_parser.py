import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

Status = Literal["passed", "failed", "error", "skipped"]


class JUnitParseError(Exception):
    """The report is oversized, unsafe, malformed, or not a JUnit suite."""


@dataclass
class ParsedTestCase:
    classname: str
    name: str
    file: str | None
    status: Status
    duration_ms: int | None
    failure_type: str | None
    failure_message: str | None


def _duration_ms(time: str | None) -> int | None:
    if time is None:
        return None
    try:
        return round(float(time) * 1000)
    except (ValueError, OverflowError):
        return None


def _pytest_file(classname: str) -> str | None:
    parts = classname.split(".")
    if len(parts) < 2 or not all(part.isidentifier() for part in parts):
        return None
    # A pytest classname can include a class after the test module.
    for index, part in enumerate(parts):
        if part.startswith("test_") or part.endswith("_test"):
            return "/".join(parts[: index + 1]) + ".py"
    return None


def _failure_details(problem) -> tuple[str | None, str | None]:
    message = problem.get("message", "").strip()
    traceback = "".join(problem.itertext()).strip()
    failure_type = problem.get("type")
    if not failure_type:
        prefix, separator, _ = (message or traceback).partition(":")
        if separator and prefix.strip().isidentifier():
            failure_type = prefix.strip()
        else:
            # pytest can end an assertion traceback with path.py:31: AssertionError.
            suffix = re.search(r"\.py:\d+:\s*([A-Za-z_]\w*)$", traceback)
            if suffix:
                failure_type = suffix.group(1)
    combined = f"{message}\n{traceback}".strip()[:4000]
    return failure_type, combined or None


def _parse_case(case) -> ParsedTestCase:
    classname = case.get("classname", "")
    file = case.get("file")
    if file is None:
        file = _pytest_file(classname)

    status: Status = "passed"
    failure_type = failure_message = None
    problem = case.find("failure")
    if problem is not None:
        status = "failed"
    else:
        problem = case.find("error")
        if problem is not None:
            status = "error"
        elif case.find("skipped") is not None:
            status = "skipped"
    if problem is not None:
        failure_type, failure_message = _failure_details(problem)

    return ParsedTestCase(
        classname=classname,
        name=case.get("name", ""),
        file=file,
        status=status,
        duration_ms=_duration_ms(case.get("time")),
        failure_type=failure_type,
        failure_message=failure_message,
    )


def parse_junit(data: bytes, max_bytes: int = 10_000_000) -> list[ParsedTestCase]:
    if len(data) > max_bytes:
        raise JUnitParseError("file too large")
    try:
        root = ElementTree.fromstring(
            data, forbid_dtd=True, forbid_entities=True, forbid_external=True
        )
    except (
        DefusedXmlException,
        ElementTree.ParseError,
        LookupError,
        ValueError,
        OverflowError,
    ) as exc:
        raise JUnitParseError("invalid or unsafe XML") from exc
    if root.tag not in ("testsuites", "testsuite"):
        raise JUnitParseError("expected a testsuites or testsuite root")
    return [_parse_case(case) for case in root.iter("testcase")]


def summarize(cases: Iterable[ParsedTestCase]) -> dict[str, int]:
    counts = {"total": 0, "passed": 0, "failed": 0, "error": 0, "skipped": 0}
    for case in cases:
        counts["total"] += 1
        counts[case.status] += 1
    return counts
