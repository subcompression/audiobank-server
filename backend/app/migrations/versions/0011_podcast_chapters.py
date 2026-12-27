"""podcast episodes: chapters, and copies kept on the server

Revision ID: 0011
Revises: 0010
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("podcast_episodes") as batch:
        batch.add_column(sa.Column("chapters", sa.Text(), nullable=True))
        batch.add_column(sa.Column("chapters_url", sa.String(2048), nullable=True))
        batch.add_column(sa.Column("saved_file", sa.String(64), nullable=True))
        batch.add_column(sa.Column("saved_bytes", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("saved_at", sa.DateTime(timezone=True), nullable=True))
    # read every feed whole once more, so the episodes already known get their chapters
    op.execute("UPDATE podcast_feeds SET etag = NULL, last_modified = NULL")


def downgrade() -> None:
    with op.batch_alter_table("podcast_episodes") as batch:
        for name in ("saved_at", "saved_bytes", "saved_file", "chapters_url", "chapters"):
            batch.drop_column(name)
