"""Tombstones for top-up UUIDs reset from the admin portal (N-01 stage 2).

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | Sequence[str] | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create topup_resets; a row blocks any later top-up POST with the same UUID."""
    op.create_table(
        "topup_resets",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("txn_uuid", sa.String(length=36), nullable=False),
        sa.Column("device_id", sa.Integer(), sa.ForeignKey("devices.id"), nullable=False),
        sa.Column(
            "status",
            sa.String(length=24),
            nullable=False,
            server_default="PENDING_DELIVERY",
        ),
        sa.Column("created_by", sa.String(length=64), nullable=False),
        sa.Column("acked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.current_timestamp(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.current_timestamp(),
        ),
        sa.UniqueConstraint("txn_uuid", name="uq_topup_resets_txn_uuid"),
        sa.CheckConstraint(
            "status IN ('PENDING_DELIVERY', 'ACKED')", name="ck_topup_resets_status"
        ),
    )


def downgrade() -> None:
    """Drop topup_resets."""
    op.drop_table("topup_resets")
