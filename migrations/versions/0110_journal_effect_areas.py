"""journal_effect_areas: the body areas a person marked for each side effect on an entry

Upgrade: creates the table (empty; every earlier entry simply has no marked areas).

Downgrade: drops it (an older Amide has no body map, so the marks are lost; the side effects themselves stay).

Revision ID: 0110
Revises: 0109
Create Date: 2026-12-02
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = '0110'
down_revision: Union[str, None] = '0109'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'journal_effect_areas',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('entry_id', sa.Integer(), sa.ForeignKey('journal_entries.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('effect', sa.String(40), nullable=False),
        sa.Column('area', sa.String(40), nullable=False),
        sa.UniqueConstraint('entry_id', 'effect', 'area', name='uq_journal_effect_area'),
    )


def downgrade() -> None:
    op.drop_table('journal_effect_areas')
