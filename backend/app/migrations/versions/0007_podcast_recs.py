"""podcast recommendations: feed categories and hidden recommendations

Revision ID: 0007
Revises: 0006
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("podcast_feeds") as batch:
        batch.add_column(sa.Column("categories", sa.Text(), nullable=True))
    op.create_table(
        "podcast_hidden_recs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("feed_url", sa.String(2048), nullable=False, unique=True),
        sa.Column("hidden_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("podcast_hidden_recs")
    with op.batch_alter_table("podcast_feeds") as batch:
        batch.drop_column("categories")
