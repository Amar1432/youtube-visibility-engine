"""Store one Telegram bot binding and private chat per workspace."""

import sqlalchemy as sa
from alembic import op

revision = "83446875f0e2"
down_revision = "02e6825e77da"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "telegram_bindings",
        sa.Column(
            "workspace_id",
            sa.Integer(),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("bot_id", sa.BigInteger(), nullable=False, unique=True),
        sa.Column("bot_username", sa.String(32), nullable=False),
        sa.Column("encrypted_token", sa.Text(), nullable=False),
        sa.Column("webhook_id", sa.Uuid(), nullable=False, unique=True),
        sa.Column("webhook_secret_digest", sa.String(64), nullable=False),
        sa.Column("pairing_id", sa.Uuid()),
        sa.Column("pairing_code_digest", sa.String(64)),
        sa.Column("pairing_expires_at", sa.DateTime(timezone=True)),
        sa.Column("chat_id", sa.BigInteger()),
        sa.Column("chat_label", sa.String(160)),
        sa.Column("chat_confirmed_at", sa.DateTime(timezone=True)),
        sa.Column("draft_alerts", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("reply_alerts", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("last_test_at", sa.DateTime(timezone=True)),
        sa.Column("last_error", sa.Text()),
    )


def downgrade() -> None:
    op.drop_table("telegram_bindings")
