"""Make the chip MAC a unique canonical hardware identity.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | Sequence[str] | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add a partial unique index on devices.hw_mac (NULL allowed until first heartbeat).

    Fails on a database that already holds two devices with the same MAC; resolve those rows
    before upgrading.
    """
    op.create_index(
        "uq_devices_hw_mac",
        "devices",
        ["hw_mac"],
        unique=True,
        sqlite_where=sa.text("hw_mac IS NOT NULL"),
    )


def downgrade() -> None:
    """Drop the hardware identity index."""
    op.drop_index("uq_devices_hw_mac", table_name="devices")
