"""Store transcript generation controls for the platform and each workspace."""

import sqlalchemy as sa
from alembic import op

revision = "f1c2a3b4d501"
down_revision = "d9c1e2f3a401"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("platform_limits", sa.Column("transcript_enabled", sa.Boolean(), nullable=True))
    op.add_column("workspaces", sa.Column("transcript_enabled", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column("workspaces", "transcript_enabled")
    op.drop_column("platform_limits", "transcript_enabled")
