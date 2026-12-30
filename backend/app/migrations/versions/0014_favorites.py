"""a heart for albums and titles instead of stars; albums with four or five stars get one

Revision ID: 0014
Revises: 0013
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "favorites",
        sa.Column("key", sa.String(1600), primary_key=True),
        sa.Column("kind", sa.String(8), nullable=False),
        sa.Column("artist", sa.String(1024), nullable=False),
        sa.Column("title", sa.String(512), nullable=False),
        sa.Column("album", sa.String(512), nullable=True),
        sa.Column("url", sa.String(2048), nullable=True),
        sa.Column("href", sa.String(1600), nullable=True),
        sa.Column("image", sa.String(2048), nullable=True),
        sa.Column("duration", sa.Float(), nullable=True),
        sa.Column("tracks", sa.JSON(), nullable=True),
        sa.Column("added_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.execute(
        "INSERT INTO favorites (key, kind, artist, title, added_at) "
        "SELECT 'album:' || album_key, 'album', artist, title, rated_at FROM album_ratings WHERE stars >= 4"
    )
    op.drop_table("album_ratings")


def downgrade() -> None:
    op.create_table(
        "album_ratings",
        sa.Column("album_key", sa.String(1600), primary_key=True),
        sa.Column("artist", sa.String(1024), nullable=False),
        sa.Column("title", sa.String(512), nullable=False),
        sa.Column("stars", sa.Integer(), nullable=False),
        sa.Column("rated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.execute(
        "INSERT INTO album_ratings (album_key, artist, title, stars, rated_at) "
        "SELECT substr(key, 7), artist, title, 5, added_at FROM favorites WHERE kind = 'album'"
    )
    op.drop_table("favorites")
