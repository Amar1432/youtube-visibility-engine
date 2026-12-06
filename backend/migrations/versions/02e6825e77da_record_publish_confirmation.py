"""Record the approved text and authorization for explicit publish confirmations."""

import sqlalchemy as sa
from alembic import op

revision = "02e6825e77da"
down_revision = "e860eba40a56"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "oauth_accounts",
        sa.Column(
            "authorization_version",
            sa.Uuid(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
    )
    op.add_column("comments", sa.Column("approved_text", sa.Text()))
    op.add_column(
        "comments", sa.Column("publish_revision", sa.Integer(), server_default="0", nullable=False)
    )
    op.add_column("comments", sa.Column("posting_authorization_version", sa.Uuid()))
    op.execute(
        "UPDATE comments SET approved_text = COALESCE(confirmed_text, text) "
        "WHERE approved_at IS NOT NULL"
    )


def downgrade() -> None:
    op.drop_column("comments", "posting_authorization_version")
    op.drop_column("comments", "publish_revision")
    op.drop_column("comments", "approved_text")
    op.drop_column("oauth_accounts", "authorization_version")
