"""Add inbox_comments and inbox_reply_drafts tables."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "c7a9d3e2f104"
down_revision = "b4f2d8e1c309"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "inbox_comments",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("workspace_id", sa.Integer(), nullable=True),
        sa.Column("posting_channel_id", sa.String(length=64), nullable=False),
        sa.Column("youtube_comment_id", sa.String(length=128), nullable=False),
        sa.Column("youtube_video_id", sa.String(length=32), nullable=False),
        sa.Column("video_title", sa.String(length=500), nullable=True),
        sa.Column("video_published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("video_view_count", sa.BigInteger(), nullable=True),
        sa.Column("video_comment_count", sa.BigInteger(), nullable=True),
        sa.Column("video_duration", sa.String(length=32), nullable=True),
        sa.Column("author_display_name", sa.String(length=255), nullable=False),
        sa.Column("author_channel_id", sa.String(length=64), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("like_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("total_reply_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "thread_replies_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("intent", sa.String(length=32), server_default="discussion", nullable=False),
        sa.Column("status", sa.String(length=32), server_default="needs_reply", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_inbox_comments_workspace_id", "inbox_comments", ["workspace_id"])
    op.create_index("ix_inbox_comments_posting_channel_id", "inbox_comments", ["posting_channel_id"])
    op.create_index("ix_inbox_comments_youtube_video_id", "inbox_comments", ["youtube_video_id"])
    op.create_index("ix_inbox_comments_published_at", "inbox_comments", ["published_at"])
    op.create_index("ix_inbox_comments_status", "inbox_comments", ["status"])
    op.create_index(
        "uq_inbox_comments_workspace_yt",
        "inbox_comments",
        ["workspace_id", "youtube_comment_id"],
        unique=True,
        postgresql_where=sa.text("workspace_id IS NOT NULL"),
    )
    op.create_index(
        "uq_inbox_comments_legacy_yt",
        "inbox_comments",
        ["youtube_comment_id"],
        unique=True,
        postgresql_where=sa.text("workspace_id IS NULL"),
    )

    op.create_table(
        "inbox_reply_drafts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("workspace_id", sa.Integer(), nullable=True),
        sa.Column("inbox_comment_id", sa.Integer(), nullable=False),
        sa.Column("tone", sa.String(length=32), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("quality_score", sa.Integer(), server_default="85", nullable=False),
        sa.Column("state", sa.String(length=32), server_default="pending_review", nullable=False),
        sa.Column("is_initial", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_text", sa.Text(), nullable=True),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("posting_channel_id", sa.String(length=64), nullable=True),
        sa.Column("posting_identity", sa.String(length=255), nullable=True),
        sa.Column("youtube_reply_id", sa.String(length=128), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["inbox_comment_id"], ["inbox_comments.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_inbox_reply_drafts_workspace_id", "inbox_reply_drafts", ["workspace_id"])
    op.create_index(
        "ix_inbox_reply_drafts_inbox_comment_id", "inbox_reply_drafts", ["inbox_comment_id"]
    )
    op.create_index("ix_inbox_reply_drafts_state", "inbox_reply_drafts", ["state"])
    op.create_index("ix_inbox_reply_drafts_posted_at", "inbox_reply_drafts", ["posted_at"])
    op.create_index(
        "ix_inbox_reply_drafts_posting_channel_id",
        "inbox_reply_drafts",
        ["posting_channel_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_inbox_reply_drafts_posting_channel_id", table_name="inbox_reply_drafts")
    op.drop_index("ix_inbox_reply_drafts_posted_at", table_name="inbox_reply_drafts")
    op.drop_index("ix_inbox_reply_drafts_state", table_name="inbox_reply_drafts")
    op.drop_index("ix_inbox_reply_drafts_inbox_comment_id", table_name="inbox_reply_drafts")
    op.drop_index("ix_inbox_reply_drafts_workspace_id", table_name="inbox_reply_drafts")
    op.drop_table("inbox_reply_drafts")

    op.drop_index("uq_inbox_comments_legacy_yt", table_name="inbox_comments")
    op.drop_index("uq_inbox_comments_workspace_yt", table_name="inbox_comments")
    op.drop_index("ix_inbox_comments_status", table_name="inbox_comments")
    op.drop_index("ix_inbox_comments_published_at", table_name="inbox_comments")
    op.drop_index("ix_inbox_comments_youtube_video_id", table_name="inbox_comments")
    op.drop_index("ix_inbox_comments_posting_channel_id", table_name="inbox_comments")
    op.drop_index("ix_inbox_comments_workspace_id", table_name="inbox_comments")
    op.drop_table("inbox_comments")
