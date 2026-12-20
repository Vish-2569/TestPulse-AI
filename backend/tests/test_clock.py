"""Application code reads time only through app.clock; scheduling uses the database clock."""

import re
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"
# Wall-clock reads; time.monotonic() (process-local intervals) is allowed.
WALL_CLOCK = re.compile(r"\b(?:datetime\.(?:now|utcnow|today)|date\.today|time\.time)\(")


def test_app_reads_wall_clock_only_in_app_clock():
    offenders = [
        f"{path.relative_to(APP.parent).as_posix()}:{number}: {line.strip()}"
        for path in sorted(APP.rglob("*.py"))
        if path.name != "clock.py"
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if WALL_CLOCK.search(line)
    ]
    assert offenders == [], "use app.clock.utcnow() or the database's now():\n" + "\n".join(
        offenders
    )
