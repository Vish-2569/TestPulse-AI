"""Request IDs, the access log line, safe 500 responses and the JSON log format."""

import json
import logging
import sys
from collections.abc import Iterator

import pytest

from app.db import get_db
from app.logging_setup import JsonFormatter, make_formatter, request_id_var
from app.main import app

ACCESS = "app.access"


def access_records(caplog):
    return [record for record in caplog.records if record.name == ACCESS]


@pytest.fixture
def logs(caplog):
    caplog.set_level(logging.INFO)
    return caplog


def test_a_valid_incoming_request_id_is_echoed_and_logged(client, logs):
    response = client.get("/api/repos", headers={"X-Request-ID": "abc-123.DEF_4"})
    assert response.status_code == 200
    assert response.headers["x-request-id"] == "abc-123.DEF_4"
    (line,) = access_records(logs)
    assert line.request_id == "abc-123.DEF_4"


@pytest.mark.parametrize("bad", ["has spaces", "x" * 129, "semi;colon", "<script>"])
def test_an_invalid_request_id_is_replaced(client, bad):
    response = client.get("/api/repos", headers={"X-Request-ID": bad})
    generated = response.headers["x-request-id"]
    assert generated != bad and len(generated) == 32 and generated.isalnum()


def test_a_request_id_is_generated_when_missing(client):
    first = client.get("/api/repos").headers["x-request-id"]
    second = client.get("/api/repos").headers["x-request-id"]
    assert len(first) == 32 and first != second


def test_one_access_line_per_request_without_the_query_string(client, logs):
    response = client.get("/api/repos?token=secret-value&x=1")
    (line,) = access_records(logs)
    assert line.method == "GET"
    assert line.path == "/api/repos"
    assert line.status == 200
    assert isinstance(line.duration_ms, float) and line.duration_ms >= 0
    assert line.request_id == response.headers["x-request-id"]
    assert "secret-value" not in line.getMessage()
    assert line.getMessage().startswith("GET /api/repos 200 ")


def test_log_lines_written_during_a_request_carry_its_id(client, logs, monkeypatch):
    def logging_session() -> Iterator[None]:
        logging.getLogger("app.test").info("inside the request")
        yield None

    monkeypatch.setitem(app.dependency_overrides, get_db, logging_session)
    response = client.get("/api/jobs/1", headers={"X-Request-ID": "req-42"})
    assert response.headers["x-request-id"] == "req-42"
    inside = [record for record in logs.records if record.getMessage() == "inside the request"]
    assert [record.request_id for record in inside] == ["req-42"]
    # Outside a request the ID is "-".
    logging.getLogger("app.test").info("outside")
    assert logs.records[-1].request_id == "-"


def test_a_500_returns_the_request_id_and_never_a_traceback(client, logs, monkeypatch):
    def broken_session() -> Iterator[None]:
        raise RuntimeError("database password is hunter2")
        yield  # pragma: no cover

    monkeypatch.setitem(app.dependency_overrides, get_db, broken_session)
    response = client.get("/api/repos", headers={"X-Request-ID": "boom-1"})
    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error", "request_id": "boom-1"}
    assert response.headers["x-request-id"] == "boom-1"
    assert "Traceback" not in response.text and "hunter2" not in response.text
    # The full traceback goes to the server log, with the same request ID.
    (error,) = [record for record in logs.records if record.name == "app.errors"]
    assert error.request_id == "boom-1"
    assert error.exc_info and "hunter2" in str(error.exc_info[1])
    (line,) = access_records(logs)
    assert (line.status, line.request_id) == (500, "boom-1")


def test_json_format_is_one_object_per_line_with_request_id_and_extras():
    formatter = make_formatter("json")
    assert isinstance(formatter, JsonFormatter)
    token = request_id_var.set("req-json")
    try:
        record = logging.getLogger(ACCESS).makeRecord(
            ACCESS,
            logging.INFO,
            __file__,
            1,
            "%s %s %s",
            ("GET", "/api/repos", 200),
            None,
            extra={"method": "GET", "path": "/api/repos", "status": 200, "duration_ms": 1.5},
        )
    finally:
        request_id_var.reset(token)
    line = formatter.format(record)
    assert "\n" not in line
    entry = json.loads(line)
    assert entry["message"] == "GET /api/repos 200"
    assert entry["request_id"] == "req-json"
    assert (entry["level"], entry["logger"]) == ("INFO", ACCESS)
    assert (entry["method"], entry["path"], entry["status"], entry["duration_ms"]) == (
        "GET",
        "/api/repos",
        200,
        1.5,
    )


def test_json_format_keeps_a_traceback_inside_the_one_line():
    formatter = make_formatter("json")
    try:
        raise ValueError("bad")
    except ValueError:
        record = logging.getLogger("x").makeRecord(
            "x", logging.ERROR, __file__, 1, "failed", (), sys.exc_info()
        )
    line = formatter.format(record)
    assert "\n" not in line
    assert "ValueError: bad" in json.loads(line)["exception"]


def test_text_format_shows_the_request_id():
    record = logging.makeLogRecord({"msg": "hello", "levelname": "INFO", "name": "app"})
    record.request_id = "req-7"
    assert "[req-7] hello" in make_formatter("text").format(record)
