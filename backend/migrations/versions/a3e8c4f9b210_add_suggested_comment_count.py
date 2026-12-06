"""Add configurable suggested_comment_count (1-5) to app_settings."""

import sqlalchemy as sa
from alembic import op

revision = "a3e8c4f9b210"
down_revision = "9c4f1d2e8a01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "app_settings",
        sa.Column("suggested_comment_count", sa.Integer(), server_default="5", nullable=False),
    )
    op.create_check_constraint(
        "ck_app_settings_suggested_comment_count",
        "app_settings",
        "suggested_comment_count >= 1 AND suggested_comment_count <= 5",
    )


def downgrade() -> None:
    op.drop_constraint("ck_app_settings_suggested_comment_count", "app_settings", type_="check")
    op.drop_column("app_settings", "suggested_comment_count")
