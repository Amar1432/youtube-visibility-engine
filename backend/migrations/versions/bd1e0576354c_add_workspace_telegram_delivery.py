"""Queue workspace Telegram alerts and deduplicate webhook updates."""

import sqlalchemy as sa
from alembic import op

revision = "bd1e0576354c"
down_revision = "83446875f0e2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "telegram_bindings",
        sa.Column(
            "review_callbacks_enabled", sa.Boolean(), server_default=sa.false(), nullable=False
        ),
    )
    op.create_table(
        "telegram_alerts",
        sa.Column(
            "workspace_id",
            sa.Integer(),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("kind", sa.String(8), primary_key=True),
        sa.Column("target_id", sa.Integer(), primary_key=True),
        sa.Column("webhook_id", sa.Uuid(), nullable=False),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("chat_confirmed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
    )
    op.create_index("ix_telegram_alerts_due_at", "telegram_alerts", ["due_at"])
    op.create_table(
        "telegram_updates",
        sa.Column(
            "workspace_id",
            sa.Integer(),
            sa.ForeignKey("telegram_bindings.workspace_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("webhook_id", sa.Uuid(), primary_key=True),
        sa.Column("update_id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index("ix_telegram_updates_received_at", "telegram_updates", ["received_at"])


def downgrade() -> None:
    op.drop_table("telegram_updates")
    op.drop_table("telegram_alerts")
    op.drop_column("telegram_bindings", "review_callbacks_enabled")
