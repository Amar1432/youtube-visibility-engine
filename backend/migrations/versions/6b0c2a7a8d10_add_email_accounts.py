"""Add verified email accounts and one-use account links."""

import sqlalchemy as sa
from alembic import op

revision = "6b0c2a7a8d10"
down_revision = "5d82daf95325"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("users", "username", existing_type=sa.String(64), nullable=True)
    op.add_column("users", sa.Column("email", sa.String(254), nullable=True))
    op.add_column(
        "users", sa.Column("email_verified_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "users", sa.Column("session_version", sa.Integer(), nullable=False, server_default="0")
    )
    op.create_unique_constraint("uq_users_email", "users", ["email"])
    op.create_table(
        "account_links",
        sa.Column("purpose", sa.String(16), nullable=False),
        sa.Column("email", sa.String(254), nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE")),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("purpose", "email"),
        sa.UniqueConstraint("digest"),
    )
    op.create_index("ix_account_links_expires_at", "account_links", ["expires_at"])


def downgrade() -> None:
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM users WHERE email IS NOT NULL OR session_version <> 0) THEN
                RAISE EXCEPTION 'Cannot downgrade with verified email accounts or reset sessions';
            END IF;
        END $$;
    """)
    op.drop_table("account_links")
    op.drop_constraint("uq_users_email", "users", type_="unique")
    op.drop_column("users", "session_version")
    op.drop_column("users", "email_verified_at")
    op.drop_column("users", "email")
    op.alter_column("users", "username", existing_type=sa.String(64), nullable=False)
