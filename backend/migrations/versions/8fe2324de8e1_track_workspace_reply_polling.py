"""Track the last scheduled reply poll per workspace."""

import sqlalchemy as sa
from alembic import op

revision = "8fe2324de8e1"
down_revision = "6b0c2a7a8d10"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("app_settings", sa.Column("last_reply_poll_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    op.drop_column("app_settings", "last_reply_poll_at")
