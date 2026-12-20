"""Label AI evidence with its original excerpt source."""

import sqlalchemy as sa

from alembic import op

revision = "97e5605ff13a"
down_revision = "76ef4188cd3c"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ai_analyses", sa.Column("excerpt_source", sa.String(), nullable=True))
    # Deleting a run clears failure_id but leaves the group and cached analysis.
    op.execute("""
        UPDATE ai_analyses AS a
        SET excerpt_source = COALESCE(
            (SELECT source FROM failures WHERE id = a.failure_id),
            CASE WHEN g.kind = 'test' THEN 'junit' ELSE 'log' END
        )
        FROM failure_groups AS g
        WHERE g.id = a.failure_group_id
    """)
    op.alter_column("ai_analyses", "excerpt_source", nullable=False)
    op.create_check_constraint(
        "ck_ai_analyses_excerpt_source", "ai_analyses", "excerpt_source IN ('junit', 'log')"
    )


def downgrade() -> None:
    op.drop_constraint("ck_ai_analyses_excerpt_source", "ai_analyses", type_="check")
    op.drop_column("ai_analyses", "excerpt_source")
