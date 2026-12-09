"""shipments.shipping_limit_ts: the seller's deadline to hand the order to the carrier

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-09 14:40:00

Existing rows get NULL; re-run the ETL (`python -m etl.run`) to fill it.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("shipments", sa.Column("shipping_limit_ts", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("shipments", "shipping_limit_ts")
