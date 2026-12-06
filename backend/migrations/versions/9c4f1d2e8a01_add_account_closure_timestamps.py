"""Add account closure timestamps to users and workspaces."""

import sqlalchemy as sa
from alembic import op

revision = "9c4f1d2e8a01"
down_revision = "7e8209de53fa"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "workspaces", sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("workspaces", "closed_at")
    op.drop_column("users", "closed_at")
