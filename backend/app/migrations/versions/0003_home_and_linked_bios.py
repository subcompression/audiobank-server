"""linked bios + artist image, play history, new releases

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-17 14:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("artist_bios", schema=None) as batch_op:
        batch_op.add_column(sa.Column("paragraphs", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("image_url", sa.String(length=1024), nullable=True))
        batch_op.add_column(sa.Column("image_page", sa.String(length=1024), nullable=True))
    # stored bios have neither links nor image yet: let the background worker refetch them
    op.execute("UPDATE fetch_state SET expires_at = '2000-01-01 00:00:00.000000' WHERE provider = 'wikipedia'")

    op.create_table(
        "play_history",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("played_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("player_id", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=True),
        sa.Column("artist", sa.String(length=512), nullable=True),
        sa.Column("album", sa.String(length=512), nullable=True),
        sa.Column("album_id", sa.Integer(), nullable=True),
        sa.Column("lms_album_id", sa.Integer(), nullable=True),
        sa.Column("coverid", sa.String(length=64), nullable=True),
        sa.Column("artwork_url", sa.String(length=1024), nullable=True),
        sa.Column("remote", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(["album_id"], ["albums.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("play_history", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_play_history_played_at"), ["played_at"], unique=False)

    op.create_table(
        "new_releases",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("release_group_mbid", sa.String(length=36), nullable=False),
        sa.Column("artist_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("artist_credit", sa.String(length=1024), nullable=False),
        sa.Column("release_date", sa.String(length=10), nullable=False),
        sa.Column("primary_type", sa.String(length=32), nullable=True),
        sa.Column("secondary_types", sa.String(length=256), nullable=False),
        sa.Column("found_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["artist_id"], ["artists.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("release_group_mbid"),
    )
    with op.batch_alter_table("new_releases", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_new_releases_artist_id"), ["artist_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_new_releases_release_date"), ["release_date"], unique=False)


def downgrade() -> None:
    op.drop_table("new_releases")
    op.drop_table("play_history")
    with op.batch_alter_table("artist_bios", schema=None) as batch_op:
        batch_op.drop_column("image_page")
        batch_op.drop_column("image_url")
        batch_op.drop_column("paragraphs")
