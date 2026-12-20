"""Mark the occurrences that reopened a resolved failure group (a regression).

Revision ID: d8f2b6a1c904
Revises: c4e7a9d2b815
"""

import sqlalchemy as sa

from alembic import op

revision = "d8f2b6a1c904"
down_revision = "c4e7a9d2b815"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Existing rows stay false: earlier reopens were not recorded per run, so they cannot be
    # attributed to a run after the fact.
    op.add_column(
        "failures",
        sa.Column("reopened_group", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("failures", "reopened_group")
