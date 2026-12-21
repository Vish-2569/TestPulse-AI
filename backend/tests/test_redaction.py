import hashlib
import uuid
from pathlib import Path

import pytest

from app.log_excerpt import Excerpt, clean_log
from app.redaction import redact, redact_excerpt, redact_lines
from tests.perf import best_of

LOGS = Path(__file__).parent / "fixtures" / "logs"

# Fake credentials are assembled at runtime so no complete token-shaped string appears in
# this file and GitHub push protection has nothing to flag.
GITHUB_CLASSIC = "ghp" + "_" + "A" * 36
GITHUB_FINE_GRAINED = "github" + "_pat_" + "B1" * 11
AWS_ACCESS_KEY = "AKIA" + "C" * 16
AWS_SESSION_KEY = "ASIA" + "D7" * 8
GOOGLE_KEY = "AI" + "za" + "E" * 35
SLACK_TOKEN = "xo" + "xb-" + "1234567890" + "-" + "abcdefghij"
JWT = "ey" + "J" + "hbGciOiJIUzI1NiJ9" + "." + "eyJzdWIiOiIxMjMifQ" + "." + "sig_nature-123"
BEARER_TOKEN = "abc123" + "DEF456" + "ghi789"
BASIC_VALUE = "dXNlcjpw" + "YXNz"
PRIVATE_KEY_HEADER = "-----BEGIN " + "RSA PRIVATE " + "KEY-----"
PRIVATE_KEY_FOOTER = "-----END " + "RSA PRIVATE " + "KEY-----"


@pytest.mark.parametrize(
    ("text", "expected", "label"),
    [
        (f"token is {GITHUB_CLASSIC}", "token is [REDACTED:github_token]", "github_token"),
        (f"use {GITHUB_FINE_GRAINED}.", "use [REDACTED:github_token].", "github_token"),
        (f"key {AWS_ACCESS_KEY} here", "key [REDACTED:aws_key] here", "aws_key"),
        (f"({AWS_SESSION_KEY})", "([REDACTED:aws_key])", "aws_key"),
        (f"GEMINI {GOOGLE_KEY}", "GEMINI [REDACTED:google_key]", "google_key"),
        (f"slack {SLACK_TOKEN} ok", "slack [REDACTED:slack_token] ok", "slack_token"),
        (f"jwt={JWT}", "jwt=[REDACTED:jwt]", "jwt"),
        (
            f"Authorization: Bearer {BEARER_TOKEN}",
            "Authorization: Bearer [REDACTED:bearer]",
            "bearer",
        ),
        (
            f"Authorization: Basic {BASIC_VALUE}",
            "Authorization: Basic [REDACTED:basic_auth]",
            "basic_auth",
        ),
        (
            "git clone https://user:" + "pa55" + "@example.com/repo.git",
            "git clone https://[REDACTED:url_credentials]@example.com/repo.git",
            "url_credentials",
        ),
        ("password=" + "hunter2", "password=[REDACTED:secret]", "secret"),
        ("mail dev" + "@example.com now", "mail [REDACTED:email] now", "email"),
    ],
)
def test_each_label_is_redacted_and_counted(text, expected, label):
    result = redact(text)
    assert result.text == expected
    assert result.counts == {label: 1}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("password=" + "hunter2", "password=[REDACTED:secret]"),
        ('api_key: "' + "abc123" + '"', 'api_key: "[REDACTED:secret]"'),
        ("'client_secret' = '" + "s3cr3t" + "'", "'client_secret' = '[REDACTED:secret]'"),
        ('{"access_token": "' + "zz99" + '"}', '{"access_token": "[REDACTED:secret]"}'),
        ("NPM_TOKEN=" + "abc" + " npm publish", "NPM_TOKEN=[REDACTED:secret] npm publish"),
        ("?access_token=" + "q1w2" + "&page=2", "?access_token=[REDACTED:secret]&page=2"),
    ],
)
def test_key_value_keeps_the_key(text, expected):
    assert redact(text).text == expected


@pytest.mark.parametrize(
    "text",
    [
        "token: ***",
        'password: "***"',
        "secret=",
        "token: ${{ secrets.GITHUB_TOKEN }}",
        "export TOKEN=$CI_TOKEN",
        "PWD: /home/runner/work/testpulse-demo",
        "https://x-access-token:***@github.com/org/repo",
        "AUTHORIZATION: basic ***",
        "Authorization: Bearer ***",
    ],
)
def test_masked_or_empty_values_are_unchanged(text):
    result = redact(text)
    assert result.text == text
    assert result.counts == {}


def test_url_credentials_keep_scheme_and_host():
    url = "https://user:" + "pa55" + "@example.com/repo.git"
    assert redact(url).text == "https://[REDACTED:url_credentials]@example.com/repo.git"
    database = "postgresql+psycopg://testpulse:" + "change-me" + "@localhost:5433/testpulse"
    assert redact(database).text == (
        "postgresql+psycopg://[REDACTED:url_credentials]@localhost:5433/testpulse"
    )


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(hashlib.sha1(b"commit").hexdigest(), id="commit-sha"),
        pytest.param(hashlib.sha256(b"artifact").hexdigest(), id="sha256"),
        pytest.param(str(uuid.UUID(int=0x1234567890ABCDEF1234567890ABCDEF)), id="uuid"),
        pytest.param("Artifact ID 17347732028", id="artifact-id"),
        pytest.param("FLAKY_RATE: 0.15", id="setting-value"),
        pytest.param("tests/test_cart.py::test_empty_cart", id="pytest-node-id"),
        pytest.param("/opt/hostedtoolcache/Python/3.12.16/x64", id="toolcache-path"),
        pytest.param("Secret source: Actions", id="secret-source"),
        pytest.param("Download action repository 'actions/checkout@v7'", id="action-download"),
        pytest.param("    @pytest.mark.timeout(2)", id="pytest-marker"),
        pytest.param("max_tokens: 4096", id="max-tokens"),
        pytest.param("uses a Bearer token for authentication", id="bearer-prose"),
        pytest.param("http://localhost:8000/api/health", id="local-url"),
    ],
)
def test_false_positives_are_left_alone(text):
    result = redact(text)
    assert result.text == text
    assert result.counts == {}


@pytest.mark.parametrize("path", sorted(LOGS.glob("*.log")), ids=lambda path: path.name)
def test_real_logs_need_no_redaction(path):
    lines = clean_log(path.read_text(encoding="utf-8"))
    redacted, counts = redact_lines(lines)
    assert counts == {}
    assert redacted == lines


def test_private_key_block_lines_are_replaced():
    lines = [
        "before",
        PRIVATE_KEY_HEADER,
        "MIIEowIBAAKCAQEA" + "x" * 40,
        "y" * 64,
        PRIVATE_KEY_FOOTER,
        "after",
    ]
    redacted, counts = redact_lines(lines)
    assert redacted == ["before", *["[REDACTED:private_key]"] * 4, "after"]
    assert counts == {"private_key": 1}
    assert len(redacted) == len(lines)


def test_redaction_is_idempotent():
    text = "\n".join(
        [
            f"token is {GITHUB_CLASSIC} and {AWS_ACCESS_KEY}",
            f"Authorization: Bearer {BEARER_TOKEN}",
            f"Authorization: Basic {BASIC_VALUE}",
            "clone https://user:" + "pa55" + "@example.com/x.git by dev" + "@example.com",
            'password="' + "hunter2" + '" api_key: ' + "abc123",
            f"{GOOGLE_KEY} {SLACK_TOKEN} {JWT} {GITHUB_FINE_GRAINED}",
            PRIVATE_KEY_HEADER,
            "body",
            PRIVATE_KEY_FOOTER,
        ]
    )
    once = redact(text)
    twice = redact(once.text)
    assert twice.text == once.text
    assert twice.counts == {}
    assert sum(once.counts.values()) == 13
    assert once.text.count("\n") == text.count("\n")


def test_redact_excerpt_keeps_line_numbers():
    excerpt = Excerpt(
        lines=[(10, "password=" + "hunter2"), (11, "plain"), (57, "token: ***")],
        start_line=10,
        end_line=57,
        total_lines=300,
        truncated=True,
        step_found=True,
    )
    redacted, counts = redact_excerpt(excerpt)
    assert redacted.lines == [(10, "password=[REDACTED:secret]"), (11, "plain"), (57, "token: ***")]
    assert counts == {"secret": 1}
    assert (redacted.start_line, redacted.end_line, redacted.total_lines) == (10, 57, 300)
    assert redacted.truncated and redacted.step_found
    assert excerpt.lines[0] == (10, "password=" + "hunter2")


@pytest.mark.perf
def test_large_log_is_fast():
    lines = []
    for index in range(200_000):
        if index % 1000 == 0:
            lines.append(f"password=hunter{index}")
        elif index % 3 == 0:
            lines.append(f"Downloading https://files.pythonhosted.org/packages/{index}/pkg.whl")
        elif index % 3 == 1:
            lines.append(f"tests/test_cart.py::test_case_{index} PASSED [ 50%]")
        else:
            lines.append(f"Fetching github.com/example/repo@{index:040x} key={index}")

    runs = []
    elapsed = best_of(lambda: runs.append(redact_lines(lines)))
    # Best of 3 is typically 0.55-1.0 s for 200,000 lines (idle vs busy laptop); 4 s is
    # about 4x the busy time, while a regex that runs on every line takes over 10 s.
    assert elapsed < 4.0
    redacted, counts = runs[-1]
    assert len(redacted) == len(lines)
    assert counts == {"secret": 200}
