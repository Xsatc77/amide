"""A dose that was drawn from more than one vial records how much came from each.

Revision ID: 0114
Revises: 0113
"""

import sqlalchemy as sa
from alembic import op

revision = "0114"
down_revision = "0113"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("dose_logs", sa.Column("vial_draws", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("dose_logs") as batch:
        batch.drop_column("vial_draws")
