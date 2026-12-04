"""Reserve vending stock for payments awaiting dispense (audit finding 6).

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | Sequence[str] | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add reserved_stock per slot and a per-transaction reservation flag."""
    op.add_column(
        "vending_slots",
        sa.Column("reserved_stock", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "transactions",
        sa.Column("vending_reserved", sa.Boolean(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    """Drop the reservation columns."""
    op.drop_column("transactions", "vending_reserved")
    op.drop_column("vending_slots", "reserved_stock")
