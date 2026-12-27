"""audiobooks: which albums are one (set by hand), and where each was left

Revision ID: 0012
Revises: 0011
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "audiobook_marks",
        sa.Column("album_key", sa.String(1600), primary_key=True),
        sa.Column("title", sa.String(512), nullable=False),
        sa.Column("is_book", sa.Boolean(), nullable=False),
        sa.Column("marked_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "audiobook_places",
        sa.Column("book_key", sa.String(1600), primary_key=True),
        sa.Column("track_url", sa.String(2048), nullable=False),
        sa.Column("track_index", sa.Integer(), nullable=False),
        sa.Column("position_s", sa.Integer(), nullable=False),
        sa.Column("finished", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column("listened_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("audiobook_places")
    op.drop_table("audiobook_marks")
