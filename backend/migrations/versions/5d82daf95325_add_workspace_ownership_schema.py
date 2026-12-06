"""add workspace ownership schema

Revision ID: 5d82daf95325
Revises: 1dc9fb765365
Create Date: 2026-12-06 10:25:50.702768

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "5d82daf95325"
down_revision: str | Sequence[str] | None = "1dc9fb765365"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


WORKSPACE_RESERVATION = (
    "workspace_id IS NOT NULL AND state IN ('scheduled', 'publishing', 'uncertain', 'posted')"
)


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "workspaces",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("owner_user_id", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["owner_user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("owner_user_id"),
    )
    op.create_table(
        "workspace_follows",
        sa.Column("workspace_id", sa.Integer(), nullable=False),
        sa.Column("channel_id", sa.Integer(), nullable=False),
        sa.Column("display_name", sa.String(length=255), nullable=False),
        sa.Column("category", sa.String(length=100), server_default="", nullable=False),
        sa.Column(
            "monitoring_started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.ForeignKeyConstraint(
            ["channel_id"],
            ["channels.id"],
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
        ),
        sa.PrimaryKeyConstraint("workspace_id", "channel_id"),
    )
    op.create_index(
        "ix_workspace_follows_channel_active",
        "workspace_follows",
        ["channel_id", "is_active"],
        unique=False,
    )
    op.create_unique_constraint("uq_videos_id_channel", "videos", ["id", "channel_id"])
    op.create_table(
        "workspace_videos",
        sa.Column("workspace_id", sa.Integer(), nullable=False),
        sa.Column("video_id", sa.Integer(), nullable=False),
        sa.Column("channel_id", sa.Integer(), nullable=False),
        sa.Column("context_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "detected_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("ready_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "processing_state", sa.String(length=32), server_default="pending", nullable=False
        ),
        sa.Column("status_reason", sa.Text(), nullable=True),
        sa.Column("retry_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("replacement_used", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["video_id", "channel_id"],
            ["videos.id", "videos.channel_id"],
            name="fk_workspace_videos_source",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "channel_id"],
            ["workspace_follows.workspace_id", "workspace_follows.channel_id"],
            name="fk_workspace_videos_follow",
        ),
        sa.PrimaryKeyConstraint("workspace_id", "video_id"),
    )
    op.create_index(
        "ix_workspace_videos_work",
        "workspace_videos",
        ["processing_state", "next_retry_at", "detected_at"],
        unique=False,
    )
    op.add_column("app_settings", sa.Column("workspace_id", sa.Integer(), nullable=True))
    op.create_unique_constraint(None, "app_settings", ["workspace_id"])
    op.create_foreign_key(None, "app_settings", "workspaces", ["workspace_id"], ["id"])
    op.add_column("comments", sa.Column("workspace_id", sa.Integer(), nullable=True))
    op.create_check_constraint(
        "ck_comments_workspace_reservation_identity",
        "comments",
        f"NOT ({WORKSPACE_RESERVATION}) OR posting_channel_id IS NOT NULL",
    )
    op.create_index(
        "ix_comments_workspace_video", "comments", ["workspace_id", "video_id"], unique=False
    )
    op.create_index(
        "uq_comments_identity_video_reservation",
        "comments",
        ["posting_channel_id", "video_id"],
        unique=True,
        postgresql_where=sa.text(WORKSPACE_RESERVATION),
    )
    op.create_index(
        "uq_comments_workspace_video_reservation",
        "comments",
        ["workspace_id", "video_id"],
        unique=True,
        postgresql_where=sa.text(WORKSPACE_RESERVATION),
    )
    op.create_foreign_key(
        "fk_comments_workspace_video",
        "comments",
        "workspace_videos",
        ["workspace_id", "video_id"],
        ["workspace_id", "video_id"],
    )
    op.add_column("oauth_accounts", sa.Column("workspace_id", sa.Integer(), nullable=True))
    op.create_index(
        "uq_oauth_accounts_workspace_posting_channel",
        "oauth_accounts",
        ["posting_channel_id"],
        unique=True,
        postgresql_where=sa.text("workspace_id IS NOT NULL"),
    )
    op.create_unique_constraint(None, "oauth_accounts", ["workspace_id"])
    op.create_foreign_key(None, "oauth_accounts", "workspaces", ["workspace_id"], ["id"])


def downgrade() -> None:
    """Remove the workspace schema before workspace data has been provisioned."""
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM workspaces) THEN
                RAISE EXCEPTION 'Cannot downgrade while personal workspaces exist';
            END IF;
        END $$;
    """)
    op.drop_index("uq_oauth_accounts_workspace_posting_channel", table_name="oauth_accounts")
    op.drop_column("oauth_accounts", "workspace_id")
    op.drop_constraint("ck_comments_workspace_reservation_identity", "comments", type_="check")
    op.drop_constraint("fk_comments_workspace_video", "comments", type_="foreignkey")
    op.drop_column("comments", "workspace_id")
    op.drop_column("app_settings", "workspace_id")
    op.drop_table("workspace_videos")
    op.drop_constraint("uq_videos_id_channel", "videos", type_="unique")
    op.drop_table("workspace_follows")
    op.drop_table("workspaces")
