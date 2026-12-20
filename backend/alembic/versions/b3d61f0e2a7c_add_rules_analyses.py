"""Allow deterministic rules results in ai_analyses and record which rule matched.

Revision ID: b3d61f0e2a7c
Revises: 97e5605ff13a
"""

import sqlalchemy as sa

from alembic import op

revision = "b3d61f0e2a7c"
down_revision = "97e5605ff13a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Every existing row is an AI row, so the new constraints hold without a backfill.
    op.add_column("ai_analyses", sa.Column("rule_id", sa.String(), nullable=True))
    op.drop_constraint("ck_ai_analyses_source", "ai_analyses", type_="check")
    op.create_check_constraint("ck_ai_analyses_source", "ai_analyses", "source IN ('ai', 'rules')")
    op.create_check_constraint(
        "ck_ai_analyses_rule_id", "ai_analyses", "(source = 'rules') = (rule_id IS NOT NULL)"
    )


def downgrade() -> None:
    # The old schema cannot hold rules rows; they are recomputed by analyze_group.
    op.execute("DELETE FROM ai_analyses WHERE source = 'rules'")
    op.drop_constraint("ck_ai_analyses_rule_id", "ai_analyses", type_="check")
    op.drop_constraint("ck_ai_analyses_source", "ai_analyses", type_="check")
    op.create_check_constraint("ck_ai_analyses_source", "ai_analyses", "source = 'ai'")
    op.drop_column("ai_analyses", "rule_id")
