"""Track workspace generation usage and scheduler order."""

import sqlalchemy as sa
from alembic import op

revision = "72a60fcd88c1"
down_revision = "8fe2324de8e1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("workspaces", sa.Column("generation_day", sa.Date()))
    op.add_column(
        "workspaces",
        sa.Column("generation_attempts", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "workspaces", sa.Column("last_generation_claim_at", sa.DateTime(timezone=True))
    )


def downgrade() -> None:
    op.drop_column("workspaces", "last_generation_claim_at")
    op.drop_column("workspaces", "generation_attempts")
    op.drop_column("workspaces", "generation_day")
