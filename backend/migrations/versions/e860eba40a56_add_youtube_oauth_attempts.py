"""Store expiring Google authorization attempts."""

import sqlalchemy as sa
from alembic import op

revision = "e860eba40a56"
down_revision = "72a60fcd88c1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "youtube_oauth_attempts",
        sa.Column(
            "user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("workspace_id", sa.Integer(), sa.ForeignKey("workspaces.id", ondelete="CASCADE")),
        sa.Column("state_digest", sa.String(64), nullable=False),
        sa.Column("session_digest", sa.String(64), nullable=False),
        sa.Column("encrypted_verifier", sa.Text()),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_youtube_oauth_attempts_expires_at", "youtube_oauth_attempts", ["expires_at"]
    )


def downgrade() -> None:
    op.drop_table("youtube_oauth_attempts")
