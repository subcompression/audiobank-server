"""zone settings keep a symbol for the zone (streamer, speaker, headphones …)

Revision ID: 0009
Revises: 0008
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("zone_settings") as batch:
        batch.add_column(sa.Column("icon", sa.String(20), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("zone_settings") as batch:
        batch.drop_column("icon")
