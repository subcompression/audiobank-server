"""artist appearances (MusicBrainz "appears on")

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-17 12:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "artist_appearances",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("artist_id", sa.Integer(), nullable=False),
        sa.Column("release_group_mbid", sa.String(length=36), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("artist_credit", sa.String(length=1024), nullable=False),
        sa.Column("year", sa.Integer(), nullable=True),
        sa.Column("primary_type", sa.String(length=32), nullable=True),
        sa.Column("secondary_types", sa.String(length=256), nullable=False),
        sa.Column("roles", sa.Text(), nullable=False),
        sa.Column("track_count", sa.Integer(), nullable=False),
        sa.Column("release_wide", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(["artist_id"], ["artists.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("artist_id", "release_group_mbid"),
    )
    with op.batch_alter_table("artist_appearances", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_artist_appearances_artist_id"), ["artist_id"], unique=False)
        batch_op.create_index(
            batch_op.f("ix_artist_appearances_release_group_mbid"), ["release_group_mbid"], unique=False
        )


def downgrade() -> None:
    with op.batch_alter_table("artist_appearances", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_artist_appearances_release_group_mbid"))
        batch_op.drop_index(batch_op.f("ix_artist_appearances_artist_id"))
    op.drop_table("artist_appearances")
