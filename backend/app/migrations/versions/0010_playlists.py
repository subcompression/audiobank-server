"""the user's own playlists: library files and streamed titles mixed

Revision ID: 0010
Revises: 0009
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "playlists",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "playlist_items",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("playlist_id", sa.Integer, sa.ForeignKey("playlists.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("url", sa.String(2048), nullable=False),
        sa.Column("lms_track_id", sa.Integer, nullable=True),
        sa.Column("lms_album_id", sa.Integer, nullable=True),
        sa.Column("title", sa.String(512), nullable=False),
        sa.Column("artist", sa.String(512), nullable=True),
        sa.Column("album", sa.String(512), nullable=True),
        sa.Column("image", sa.String(2048), nullable=True),
        sa.Column("duration", sa.Float, nullable=True),
    )
    op.create_index("ix_playlist_items_playlist_position", "playlist_items", ["playlist_id", "position"])


def downgrade() -> None:
    op.drop_index("ix_playlist_items_playlist_position", "playlist_items")
    op.drop_table("playlist_items")
    op.drop_table("playlists")
