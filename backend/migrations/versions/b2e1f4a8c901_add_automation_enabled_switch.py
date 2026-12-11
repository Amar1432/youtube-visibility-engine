"""Add per-workspace automation_enabled master switch to app_settings."""

import sqlalchemy as sa
from alembic import op

revision = "b2e1f4a8c901"
down_revision = "a7d4e9b2c103"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "app_settings",
        sa.Column(
            "automation_enabled",
            sa.Boolean(),
            server_default="true",
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("app_settings", "automation_enabled")
