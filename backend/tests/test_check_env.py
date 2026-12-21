import runpy
import subprocess
import sys
from pathlib import Path

import pytest

CHECK_ENV = Path(__file__).resolve().parents[2] / "deploy" / "check_env.py"
is_valid_domain = runpy.run_path(str(CHECK_ENV))["is_valid_domain"]


@pytest.mark.parametrize(
    ("domain", "expected"),
    [
        ("a.io", True),
        ("1.ci-2.test", True),
        ("a" * 63 + "." + "z" * 63, True),
        ("a" * 61 + "-.com", True),
        ("a" * 62 + "-.com", False),
        ("a" * 64 + ".com", False),
        ("a." + "z" * 64, False),
        ("localhost", False),
        (".com", False),
        ("a..com", False),
        ("a.com.", False),
        ("-a.com", False),
        ("A.com", False),
        ("a_b.com", False),
        ("café.com", False),
        ("a.c", False),
        ("a.c1", False),
        ("https://a.com", False),
    ],
)
def test_domain_preserves_original_rules(domain: str, expected: bool) -> None:
    assert is_valid_domain(domain) is expected


@pytest.mark.perf
def test_domain_rejects_long_ambiguous_input_quickly() -> None:
    # Bound the runtime even if a future regex regression hangs the matcher.
    check = (
        "from check_env import is_valid_domain\n"
        "prefix = 'aaa.' * 25_000\n"
        "assert is_valid_domain(prefix + 'com')\n"
        "assert not is_valid_domain(prefix + '-bad.com')\n"
    )
    subprocess.run(
        [sys.executable, "-c", check],
        cwd=CHECK_ENV.parent,
        check=True,
        timeout=3,
    )
