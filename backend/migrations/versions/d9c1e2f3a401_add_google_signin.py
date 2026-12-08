"""Add separate Google sign-in identities and authorization attempts."""

import sqlalchemy as sa
from alembic import op

revision = "d9c1e2f3a401"
down_revision = "c7a9d3e2f104"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "google_login_identities",
        sa.Column("subject", sa.String(255), primary_key=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
    )
    op.create_table(
        "google_login_attempts",
        sa.Column("state_digest", sa.String(64), primary_key=True),
        sa.Column("browser_digest", sa.String(64), nullable=False),
        sa.Column("encrypted_verifier", sa.Text(), nullable=True),
        sa.Column("nonce", sa.String(64), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE")),
        sa.Column("session_digest", sa.String(64)),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("google_login_attempts")
    op.drop_table("google_login_identities")
