"""BAC Water is good for 90 days from first use, not 60

Upgrade: an open BAC Water bottle still on the old 60-day date gets 90 days from the day it was opened. A stored setting of 60 (the Settings
form saved its prefilled number) goes back to empty, which means the default. Bottles of someone who chose their own number, dates set by
hand, discarded bottles and mixed peptide vials are left alone.

Downgrade: nothing to undo (the dates stay).

Revision ID: 0111
Revises: 0110
Create Date: 2026-12-14
"""
from typing import Sequence, Union

from alembic import op

revision: str = '0111'
down_revision: Union[str, None] = '0110'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "UPDATE active_vials SET discard_by = date(date_mixed, '+90 days') "
        "WHERE discarded_at IS NULL AND discard_by = date(date_mixed, '+60 days') "
        "AND inventory_item_id IN (SELECT id FROM inventory_items WHERE category = 'BAC Water') "
        "AND owner_id NOT IN (SELECT id FROM users WHERE bac_bottle_days IS NOT NULL AND bac_bottle_days != 60)")
    op.execute("UPDATE users SET bac_bottle_days = NULL WHERE bac_bottle_days = 60")


def downgrade() -> None:
    pass
