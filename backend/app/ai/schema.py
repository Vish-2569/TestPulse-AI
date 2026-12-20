from typing import Annotated, Literal

from pydantic import BaseModel, Field

Category = Literal[
    "test_assertion",
    "dependency",
    "build_or_compile",
    "timeout",
    "infrastructure",
    "configuration",
    "suspected_flaky",
    "unknown",
]


class AnalysisOut(BaseModel):
    """The structured root-cause analysis the model must return."""

    category: Category
    summary: str = Field(max_length=300)
    likely_cause: str = Field(max_length=500)
    next_step: str = Field(max_length=500)
    # Line numbers of the excerpt lines that support the analysis.
    evidence_lines: list[Annotated[int, Field(ge=1)]] = Field(min_length=1, max_length=10)
    confidence: float = Field(ge=0, le=1)
