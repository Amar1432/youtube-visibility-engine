"""Add single-superadmin role, platform default limits, and workspace limit overrides."""

import sqlalchemy as sa
from alembic import op

revision = "b4f2d8e1c309"
down_revision = "a3e8c4f9b210"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("is_superadmin", sa.Boolean(), server_default="false", nullable=False),
    )
    op.create_index(
        "uq_users_single_superadmin",
        "users",
        ["is_superadmin"],
        unique=True,
        postgresql_where=sa.text("is_superadmin IS TRUE"),
    )
    # Designate the existing legacy admin owner as the sole superadmin if present.
    op.execute(
        sa.text(
            "UPDATE users SET is_superadmin = true "
            "WHERE id = ("
            "  SELECT id FROM users WHERE username IS NOT NULL AND is_active IS TRUE "
            "  ORDER BY (username = 'admin') DESC, id ASC LIMIT 1"
            ") "
            "AND NOT EXISTS (SELECT 1 FROM users WHERE is_superadmin IS TRUE)"
        )
    )

    op.add_column("workspaces", sa.Column("follow_limit", sa.Integer(), nullable=True))
    op.add_column(
        "workspaces", sa.Column("daily_generation_limit", sa.Integer(), nullable=True)
    )
    op.add_column("workspaces", sa.Column("daily_publish_limit", sa.Integer(), nullable=True))
    op.create_check_constraint(
        "ck_ws_follow_limit", "workspaces", "follow_limit IS NULL OR follow_limit >= 1"
    )
    op.create_check_constraint(
        "ck_ws_daily_generation_limit",
        "workspaces",
        "daily_generation_limit IS NULL OR daily_generation_limit >= 1",
    )
    op.create_check_constraint(
        "ck_ws_daily_publish_limit",
        "workspaces",
        "daily_publish_limit IS NULL OR daily_publish_limit >= 1",
    )

    op.create_table(
        "platform_limits",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("registration_enabled", sa.Boolean(), nullable=True),
        sa.Column("max_active_accounts", sa.Integer(), nullable=True),
        sa.Column("max_monitored_channels", sa.Integer(), nullable=True),
        sa.Column("workspace_follow_limit", sa.Integer(), nullable=True),
        sa.Column("workspace_daily_generation_limit", sa.Integer(), nullable=True),
        sa.Column("global_daily_generation_limit", sa.Integer(), nullable=True),
        sa.Column("daily_publish_limit", sa.Integer(), nullable=True),
        sa.Column("global_daily_publish_limit", sa.Integer(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("id = 1", name="ck_platform_limits_singleton"),
        sa.CheckConstraint(
            "max_active_accounts IS NULL OR max_active_accounts >= 1",
            name="ck_pl_max_active_accounts",
        ),
        sa.CheckConstraint(
            "max_monitored_channels IS NULL OR max_monitored_channels >= 1",
            name="ck_pl_max_monitored_channels",
        ),
        sa.CheckConstraint(
            "workspace_follow_limit IS NULL OR workspace_follow_limit >= 1",
            name="ck_pl_workspace_follow_limit",
        ),
        sa.CheckConstraint(
            "workspace_daily_generation_limit IS NULL OR workspace_daily_generation_limit >= 1",
            name="ck_pl_workspace_daily_generation_limit",
        ),
        sa.CheckConstraint(
            "global_daily_generation_limit IS NULL OR global_daily_generation_limit >= 1",
            name="ck_pl_global_daily_generation_limit",
        ),
        sa.CheckConstraint(
            "daily_publish_limit IS NULL OR daily_publish_limit >= 1",
            name="ck_pl_daily_publish_limit",
        ),
        sa.CheckConstraint(
            "global_daily_publish_limit IS NULL OR global_daily_publish_limit >= 1",
            name="ck_pl_global_daily_publish_limit",
        ),
    )


def downgrade() -> None:
    op.drop_table("platform_limits")
    op.drop_constraint("ck_ws_daily_publish_limit", "workspaces", type_="check")
    op.drop_constraint("ck_ws_daily_generation_limit", "workspaces", type_="check")
    op.drop_constraint("ck_ws_follow_limit", "workspaces", type_="check")
    op.drop_column("workspaces", "daily_publish_limit")
    op.drop_column("workspaces", "daily_generation_limit")
    op.drop_column("workspaces", "follow_limit")
    op.drop_index("uq_users_single_superadmin", table_name="users")
    op.drop_column("users", "is_superadmin")
