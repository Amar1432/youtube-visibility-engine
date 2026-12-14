"""Add custom_tones JSONB column on app_settings, workspace_follows, and channels."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "d4e8f2a1c902"
down_revision = "c3f9a1b4d205"
branch_labels = None
depends_on = None

_TABLES = ("app_settings", "workspace_follows", "channels")


def upgrade() -> None:
    for table_name in _TABLES:
        op.add_column(
            table_name,
            sa.Column("custom_tones", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        )


def downgrade() -> None:
    for table_name in _TABLES:
        op.drop_column(table_name, "custom_tones")
