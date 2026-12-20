"""Store GitHub's per-workflow run number (the "#22" shown on GitHub).

Revision ID: c4e7a9d2b815
Revises: b3d61f0e2a7c
"""

import sqlalchemy as sa

from alembic import op

revision = "c4e7a9d2b815"
down_revision = "b3d61f0e2a7c"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Nullable: existing runs get their number from the next sync (no extra GitHub calls).
    op.add_column("workflow_runs", sa.Column("run_number", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("workflow_runs", "run_number")
