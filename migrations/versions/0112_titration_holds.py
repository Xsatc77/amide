"""titration_holds: staying at one titration dose until Continue Titration

Upgrade: creates the table (empty; every protocol carries on as before).

Downgrade: drops it (an older Amide has no holds, so the schedule goes back to its own weeks).

Revision ID: 0112
Revises: 0111
Create Date: 2026-12-14
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = '0112'
down_revision: Union[str, None] = '0111'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'titration_holds',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('protocol_item_id', sa.Integer(), sa.ForeignKey('protocol_items.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('start_date', sa.Date(), nullable=False),
        sa.Column('end_date', sa.Date(), nullable=True),
        sa.Column('dose', sa.Float(), nullable=False),
        sa.Column('resume_day', sa.Integer(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table('titration_holds')
