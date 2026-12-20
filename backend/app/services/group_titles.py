"""Show people the real failure message instead of the normalised group title.

Grouping keys on the normalised signature (numbers become <N>, addresses <ADDR>, ...), and the
stored title is its first non-location line. For display, the same line is looked up in the
newest occurrence's excerpt, which is stored already redacted.
"""

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Failure, WorkflowRun
from app.normalise import normalise_line
from app.services.failure_grouping import TITLE_LENGTH

_NUMBERED_LINE = re.compile(r"^ *\d+ \| (.*)$")


def display_title(excerpt: str | None, title: str) -> str:
    """The real message behind a normalised title, from an (already redacted) excerpt.

    The stored title is the first non-location line of the normalised signature, e.g.
    "assert <N> == <N>". The excerpt line whose normalised form equals it is the message
    people saw ("assert 4.5 == 6"). Falls back to the stored title.
    """
    if not excerpt:
        return title
    for raw in excerpt.splitlines():
        numbered = _NUMBERED_LINE.match(raw)
        line = (numbered.group(1) if numbered else raw).strip()
        if line.startswith(("E ", "E\t")):
            line = line[1:].strip()
        if line and normalise_line(line) == title:
            return line[:TITLE_LENGTH]
    return title


def latest_excerpts(db: Session, group_ids: list[int]) -> dict[int, str]:
    """The newest non-empty occurrence excerpt of each group, in one query."""
    if not group_ids:
        return {}
    rows = db.execute(
        select(Failure.group_id, Failure.excerpt)
        .join(WorkflowRun, WorkflowRun.id == Failure.run_id)
        .where(Failure.group_id.in_(group_ids), Failure.excerpt.op("~")(r"\S"))
        .distinct(Failure.group_id)
        .order_by(
            Failure.group_id,
            WorkflowRun.created_at.desc(),
            WorkflowRun.id.desc(),
            Failure.id.desc(),
        )
    )
    return dict(rows.tuples().all())


def with_display_titles(db: Session, rows, id_key: str = "id") -> list[dict]:
    """Copy rows (mappings with a group id and a title), replacing each title with its real message."""
    items = [dict(row) for row in rows]
    excerpts = latest_excerpts(db, [item[id_key] for item in items])
    for item in items:
        item["title"] = display_title(excerpts.get(item[id_key]), item["title"])
    return items
