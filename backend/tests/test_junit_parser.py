from pathlib import Path

import pytest

from app.junit_parser import JUnitParseError, parse_junit, summarize

FIXTURES = Path(__file__).parent / "fixtures" / "junit"
CART = [
    "test_empty_cart",
    "test_total_includes_quantities_and_multiple_items",
    "test_remove_item_removes_all_units_of_that_item",
    "test_discount_can_be_changed_or_cleared",
    "test_negative_price_raises_value_error",
    "test_negative_quantity_raises_value_error",
    "test_out_of_range_discount_raises_value_error[-1]",
    "test_out_of_range_discount_raises_value_error[101]",
]
FLAKY = "test_inventory_sync_is_flaky"
INVENTORY = "test_inventory_api_responds"
DISCOUNT = "test_discount_can_be_changed_or_cleared"
VITEST = [
    "shows the API version when the health check returns 200",
    "shows API offline on failure and lets the user retry",
]


def report(filename: str):
    return parse_junit((FIXTURES / filename).read_bytes())


@pytest.mark.parametrize(
    ("filename", "names", "total", "passed", "failed", "error"),
    [
        ("main_all_passed.xml", [*CART, FLAKY], 9, 9, 0, 0),
        ("main_flaky_failed.xml", [*CART, FLAKY], 9, 8, 1, 0),
        ("timeout.xml", [*CART, FLAKY, INVENTORY], 10, 9, 1, 0),
        ("missing_dependency.xml", ["tests.test_money"], 1, 0, 0, 1),
        ("assertion_bug.xml", [*CART, FLAKY], 9, 7, 2, 0),
        ("vitest_frontend.xml", VITEST, 2, 2, 0, 0),
    ],
)
def test_real_report_names_and_summary(filename, names, total, passed, failed, error):
    cases = report(filename)
    assert [case.name for case in cases] == names
    assert summarize(cases) == {
        "total": total,
        "passed": passed,
        "failed": failed,
        "error": error,
        "skipped": 0,
    }


def test_pytest_cart_files_and_parametrized_names():
    cases = report("main_all_passed.xml")
    cart = [case for case in cases if case.classname == "tests.test_cart"]
    assert [case.name for case in cart] == CART
    assert all(case.file == "tests/test_cart.py" for case in cart)
    assert all(case.duration_ms == 0 and case.status == "passed" for case in cases)


def test_flaky_failure():
    cases = report("main_flaky_failed.xml")
    (failed,) = [case for case in cases if case.status == "failed"]
    assert failed.name == FLAKY
    assert failed.failure_type == "Failed"
    assert "Simulated inventory sync timeout" in failed.failure_message
    assert all(case.status == "passed" for case in cases if case.name != FLAKY)


def test_timeout():
    (failed,) = [case for case in report("timeout.xml") if case.status == "failed"]
    assert failed.name == INVENTORY
    assert failed.duration_ms == 2000
    assert "Timeout" in failed.failure_message


def test_pytest_collection_error_is_retained():
    (case,) = report("missing_dependency.xml")
    assert case.classname == ""
    assert case.name == "tests.test_money"
    assert case.status == "error"
    assert "babel" in case.failure_message


def test_assertion_type_from_pytest_traceback():
    failed = {case.name: case for case in report("assertion_bug.xml") if case.status == "failed"}
    assert set(failed) == {DISCOUNT, FLAKY}
    assert failed[DISCOUNT].failure_type == "AssertionError"
    assert "4.5" in failed[DISCOUNT].failure_message
    assert failed[FLAKY].failure_type == "Failed"


def test_vitest_paths_and_rounded_times():
    cases = report("vitest_frontend.xml")
    assert all(case.classname == "src/App.test.tsx" and case.file is None for case in cases)
    assert [case.duration_ms for case in cases] == [187, 323]


def test_rejects_billion_laughs_style_nested_entities():
    # A bounded two-level example exercises the DTD rejection without a large expansion.
    data = b"""<!DOCTYPE testsuites [
        <!ENTITY laugh "ha">
        <!ENTITY laughs "&laugh;&laugh;">
    ]><testsuites>&laughs;</testsuites>"""
    with pytest.raises(JUnitParseError):
        parse_junit(data)


def test_rejects_external_entity_declaration():
    data = b"""<!DOCTYPE testsuite [
        <!ENTITY external SYSTEM "file:///etc/passwd">
    ]><testsuite/>"""
    with pytest.raises(JUnitParseError):
        parse_junit(data)


@pytest.mark.parametrize(
    "data",
    [
        b"<!DOCTYPE testsuite><testsuite/>",
        b"<testsuite><testcase></testsuite>",
        b"<html/>",
        b'<?xml version="1.0" encoding="unknown-encoding"?><testsuite/>',
    ],
)
def test_rejects_invalid_reports(data):
    with pytest.raises(JUnitParseError):
        parse_junit(data)


def test_size_limit_is_inclusive():
    data = b"<testsuites/>"
    with pytest.raises(JUnitParseError, match="^file too large$"):
        parse_junit(data, max_bytes=len(data) - 1)
    assert parse_junit(data, max_bytes=len(data)) == []


def test_empty_suite_collection():
    assert parse_junit(b"<testsuites/>") == []


@pytest.mark.parametrize("time", ["abc", "NaN", "inf", "1e308"])
def test_invalid_time_keeps_case(time):
    data = f'<testsuite><testcase name="example" time="{time}"/></testsuite>'
    (case,) = parse_junit(data.encode())
    assert case.duration_ms is None
    assert case.status == "passed"


def test_nested_suite_skipped_and_explicit_file():
    cases = parse_junit(b"""<testsuite><testsuite>
        <testcase classname="tests.test_cart" name="skip" file="custom.py"><skipped/></testcase>
    </testsuite></testsuite>""")
    (case,) = cases
    assert case.status == "skipped"
    assert case.file == "custom.py"
    assert case.duration_ms is None
    assert summarize(cases)["skipped"] == 1


def test_failure_metadata_priority_and_message_limit():
    data = (
        b"""<testsuite><testcase name="example">
        <failure type="CustomFailure" message="Failed: reason">"""
        + b"x" * 5000
        + b"""</failure>
    </testcase></testsuite>"""
    )
    (case,) = parse_junit(data)
    assert case.failure_type == "CustomFailure"
    assert case.failure_message == ("Failed: reason\n" + "x" * 5000)[:4000]
