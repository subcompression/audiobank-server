"""play history keeps the stream address, so podcasts and radio are told apart from TIDAL

Revision ID: 0008
Revises: 0007
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("play_history") as batch:
        batch.add_column(sa.Column("url", sa.String(2048), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("play_history") as batch:
        batch.drop_column("url")
