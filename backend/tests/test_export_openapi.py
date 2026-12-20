"""The OpenAPI export is stable and needs no server or database."""

import json

from scripts import export_openapi


def test_export_is_stable_sorted_and_lf(tmp_path):
    first = tmp_path / "first.json"
    second = tmp_path / "second.json"
    export_openapi.main(["--output", str(first)])
    export_openapi.main(["--output", str(second)])
    data = first.read_bytes()
    assert data == second.read_bytes()
    assert b"\r\n" not in data and data.endswith(b"}\n")
    schema = json.loads(data)
    assert list(schema) == sorted(schema)
    assert {"/api/health", "/api/repos", "/api/failure-groups/{group_id}/analysis"} <= set(
        schema["paths"]
    )


def test_default_output_is_the_frontend_contract():
    assert export_openapi.OUTPUT.parts[-4:] == ("frontend", "src", "api", "openapi.json")
