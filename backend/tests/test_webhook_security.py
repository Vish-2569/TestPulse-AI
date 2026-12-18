import hmac

import pytest

from app.webhook_security import verify_signature

SECRET = "test-secret"
BODY = b'{"action": "completed"}'
DIGEST = hmac.new(SECRET.encode(), BODY, "sha256").hexdigest()
SIGNATURE = f"sha256={DIGEST}"


def test_correct_signature():
    assert verify_signature(SECRET, BODY, SIGNATURE)


def test_wrong_secret():
    assert not verify_signature("different-secret", BODY, SIGNATURE)


def test_tampered_body():
    assert not verify_signature(SECRET, BODY + b" ", SIGNATURE)


def test_missing_header():
    assert not verify_signature(SECRET, BODY, None)


def test_missing_prefix():
    assert not verify_signature(SECRET, BODY, DIGEST)


@pytest.mark.parametrize("digest", ["", DIGEST.upper(), "g" * 64, "é" * 64])
def test_malformed_digest(digest):
    assert not verify_signature(SECRET, BODY, f"sha256={digest}")
