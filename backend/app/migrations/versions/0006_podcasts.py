"""podcasts: subscribed feeds and their episodes

Revision ID: 0006
Revises: 0005
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "podcast_feeds",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("feed_url", sa.String(2048), nullable=False, unique=True),
        sa.Column("title", sa.String(512), nullable=False),
        sa.Column("author", sa.String(512)),
        sa.Column("description", sa.Text()),
        sa.Column("image_url", sa.String(2048)),
        sa.Column("link", sa.String(2048)),
        sa.Column("subscribed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True)),
        sa.Column("last_error", sa.String(512)),
        sa.Column("etag", sa.String(256)),
        sa.Column("last_modified", sa.String(64)),
    )
    op.create_table(
        "podcast_episodes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("feed_id", sa.Integer(), sa.ForeignKey("podcast_feeds.id", ondelete="CASCADE"), nullable=False),
        sa.Column("guid", sa.String(1024), nullable=False),
        sa.Column("title", sa.String(1024), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("published", sa.DateTime(timezone=True)),
        sa.Column("duration_s", sa.Integer()),
        sa.Column("audio_url", sa.String(2048), nullable=False),
        sa.Column("mime", sa.String(64)),
        sa.Column("image_url", sa.String(2048)),
        sa.Column("position_s", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("played", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column("listened_at", sa.DateTime(timezone=True)),
        sa.Column("later_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("feed_id", "guid"),
    )
    op.create_index("ix_podcast_episodes_feed_id", "podcast_episodes", ["feed_id"])
    op.create_index("ix_podcast_episodes_published", "podcast_episodes", ["published"])
    op.create_index("ix_podcast_episodes_audio_url", "podcast_episodes", ["audio_url"])


def downgrade() -> None:
    op.drop_table("podcast_episodes")
    op.drop_table("podcast_feeds")
