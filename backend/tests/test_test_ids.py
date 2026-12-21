"""No test id may look like a GitHub Actions workflow command (see conftest)."""

import pytest

from tests.conftest import annotation_markers_in_ids


@pytest.mark.parametrize(
    ("nodeid", "flagged"),
    [
        pytest.param("tests/test_a.py::test_x", False, id="plain"),
        pytest.param("tests/test_a.py::TestCase::test_x[short-id]", False, id="class-and-param"),
        pytest.param("tests/test_a.py::test_x[##[error]boom]", True, id="error-annotation"),
        pytest.param(
            "tests/test_a.py::test_x[::error file=a.py::boom]", True, id="workflow-command"
        ),
        pytest.param("tests/test_a.py::test_x[tests/b.py::test_y]", True, id="node-id-in-param"),
    ],
)
def test_the_checker_flags_markers_only_in_parameter_ids(nodeid, flagged):
    assert annotation_markers_in_ids([nodeid]) == ([nodeid] if flagged else [])


def test_no_collected_test_id_contains_an_annotation_marker(request):
    assert annotation_markers_in_ids(item.nodeid for item in request.session.items) == []
