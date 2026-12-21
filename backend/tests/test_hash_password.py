"""scripts.hash_password prints only an argon2id hash and never the password."""

import pytest
from argon2 import PasswordHasher

from scripts import hash_password

PASSWORD = "correct horse battery staple"  # test-only value


def run(monkeypatch, capsys, answers):
    replies = iter(answers)
    monkeypatch.setattr(hash_password, "getpass", lambda prompt: next(replies))
    code = hash_password.main()
    out, err = capsys.readouterr()
    return code, out, err


def test_prints_only_the_argon2id_hash(monkeypatch, capsys):
    code, out, err = run(monkeypatch, capsys, [PASSWORD, PASSWORD])
    assert code == 0
    (line,) = out.splitlines()
    assert line.startswith("$argon2id$")
    assert PasswordHasher().verify(line, PASSWORD)
    assert PASSWORD not in out and PASSWORD not in err


@pytest.mark.parametrize(
    ("answers", "message"),
    [
        (["short-pw"], "Use at least 12 characters."),
        ([PASSWORD, PASSWORD + "!"], "The passwords do not match."),
    ],
)
def test_refuses_short_or_mismatched_passwords(monkeypatch, capsys, answers, message):
    code, out, err = run(monkeypatch, capsys, answers)
    assert code == 1
    assert out == ""
    assert err.strip() == message
    for answer in answers:
        assert answer not in err
