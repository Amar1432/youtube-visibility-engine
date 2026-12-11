"""Add channel-level override columns on workspace_follows and channels."""

import sqlalchemy as sa
from alembic import op

revision = "c3f9a1b4d205"
down_revision = "b2e1f4a8c901"
branch_labels = None
depends_on = None

_OVERRIDE_TABLES = ("workspace_follows", "channels")


def upgrade() -> None:
    for table_name in _OVERRIDE_TABLES:
        op.add_column(
            table_name,
            sa.Column("custom_generation_prompt", sa.Text(), nullable=True),
        )
        op.add_column(
            table_name,
            sa.Column("auto_reply_enabled", sa.Boolean(), nullable=True),
        )
        op.add_column(
            table_name,
            sa.Column("shorts_comments_enabled", sa.Boolean(), nullable=True),
        )
        op.add_column(
            table_name,
            sa.Column("automation_enabled", sa.Boolean(), nullable=True),
        )


def downgrade() -> None:
    for table_name in _OVERRIDE_TABLES:
        op.drop_column(table_name, "automation_enabled")
        op.drop_column(table_name, "shorts_comments_enabled")
        op.drop_column(table_name, "auto_reply_enabled")
        op.drop_column(table_name, "custom_generation_prompt")
