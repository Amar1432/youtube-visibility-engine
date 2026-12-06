"""Return unconfirmed legacy work to review and preserve unresolved sends."""

from alembic import op

revision = "7e8209de53fa"
down_revision = "bd1e0576354c"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE comments
        SET state = 'uncertain',
            last_error = 'Dispatch interrupted during upgrade. Verify on YouTube before retrying.'
        WHERE workspace_id IS NULL
          AND (state = 'publishing' OR (state = 'scheduled' AND in_flight_at IS NOT NULL))
        """
    )
    # The legacy queue cannot tell old Telegram schedules from explicit web confirmations.
    op.execute(
        """
        UPDATE comments
        SET state = 'pending_review', approved_at = NULL, approved_text = NULL,
            due_at = NULL, confirmed_text = NULL, posting_channel_id = NULL,
            posting_identity = NULL, posting_authorization_version = NULL,
            last_error = 'Review this draft and confirm Publish again after the upgrade.'
        WHERE workspace_id IS NULL
          AND (
              state = 'scheduled' OR
              (state = 'approved' AND (approved_at IS NULL OR approved_text IS DISTINCT FROM text))
          )
        """
    )
    op.execute(
        """
        UPDATE app_settings SET auto_reply_enabled = false, auto_like_enabled = false
        WHERE auto_reply_enabled OR auto_like_enabled
        """
    )


def downgrade() -> None:
    # A rollback must never restore cancelled schedules or turn automatic writes back on.
    pass
