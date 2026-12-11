"""Add video shorts metadata and workspace shorts comments toggle."""

import sqlalchemy as sa
from alembic import op

revision = "a7d4e9b2c103"
down_revision = "f1c2a3b4d501"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("videos", sa.Column("duration_seconds", sa.Integer(), nullable=True))
    op.add_column(
        "videos",
        sa.Column("is_short", sa.Boolean(), server_default="false", nullable=False),
    )
    op.add_column(
        "app_settings",
        sa.Column(
            "shorts_comments_enabled",
            sa.Boolean(),
            server_default="true",
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("app_settings", "shorts_comments_enabled")
    op.drop_column("videos", "is_short")
    op.drop_column("videos", "duration_seconds")
