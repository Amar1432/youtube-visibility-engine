from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


class User(Base):
    """Legacy username or verified email account."""

    __tablename__ = "users"
    __table_args__ = (
        Index(
            "uq_users_single_superadmin",
            "is_superadmin",
            unique=True,
            postgresql_where=text("is_superadmin IS TRUE"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str | None] = mapped_column(String(64), unique=True, index=True)
    email: Mapped[str | None] = mapped_column(String(254), unique=True)
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    session_version: Mapped[int] = mapped_column(Integer, server_default="0")
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_superadmin: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class AccountLink(Base):
    """Latest one-use email challenge for an address and purpose."""

    __tablename__ = "account_links"

    purpose: Mapped[str] = mapped_column(String(16), primary_key=True)
    email: Mapped[str] = mapped_column(String(254), primary_key=True)
    digest: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class Workspace(Base):
    """Personal workspace owned by one user."""

    __tablename__ = "workspaces"
    __table_args__ = (
        CheckConstraint("follow_limit IS NULL OR follow_limit >= 1", name="ck_ws_follow_limit"),
        CheckConstraint(
            "daily_generation_limit IS NULL OR daily_generation_limit >= 1",
            name="ck_ws_daily_generation_limit",
        ),
        CheckConstraint(
            "daily_publish_limit IS NULL OR daily_publish_limit >= 1",
            name="ck_ws_daily_publish_limit",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), unique=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    generation_day: Mapped[date | None] = mapped_column(Date)
    generation_attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    last_generation_claim_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    transcript_enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    follow_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    daily_generation_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    daily_publish_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)


class PlatformLimits(Base):
    """Singleton superadmin-editable defaults overriding env-configured capacity limits."""

    __tablename__ = "platform_limits"
    __table_args__ = (
        CheckConstraint("id = 1", name="ck_platform_limits_singleton"),
        CheckConstraint(
            "max_active_accounts IS NULL OR max_active_accounts >= 1",
            name="ck_pl_max_active_accounts",
        ),
        CheckConstraint(
            "max_monitored_channels IS NULL OR max_monitored_channels >= 1",
            name="ck_pl_max_monitored_channels",
        ),
        CheckConstraint(
            "workspace_follow_limit IS NULL OR workspace_follow_limit >= 1",
            name="ck_pl_workspace_follow_limit",
        ),
        CheckConstraint(
            "workspace_daily_generation_limit IS NULL OR workspace_daily_generation_limit >= 1",
            name="ck_pl_workspace_daily_generation_limit",
        ),
        CheckConstraint(
            "global_daily_generation_limit IS NULL OR global_daily_generation_limit >= 1",
            name="ck_pl_global_daily_generation_limit",
        ),
        CheckConstraint(
            "daily_publish_limit IS NULL OR daily_publish_limit >= 1",
            name="ck_pl_daily_publish_limit",
        ),
        CheckConstraint(
            "global_daily_publish_limit IS NULL OR global_daily_publish_limit >= 1",
            name="ck_pl_global_daily_publish_limit",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    transcript_enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    registration_enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    max_active_accounts: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_monitored_channels: Mapped[int | None] = mapped_column(Integer, nullable=True)
    workspace_follow_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    workspace_daily_generation_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    global_daily_generation_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    daily_publish_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    global_daily_publish_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class WorkspaceFollow(Base):
    """A workspace's monitoring preferences for a shared channel."""

    __tablename__ = "workspace_follows"
    __table_args__ = (Index("ix_workspace_follows_channel_active", "channel_id", "is_active"),)

    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id"), primary_key=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id"), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(255))
    category: Mapped[str] = mapped_column(String(100), server_default="")
    monitoring_started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")
    custom_generation_prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    custom_tones: Mapped[list[dict[str, str]] | None] = mapped_column(JSONB, nullable=True)
    auto_reply_enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    shorts_comments_enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    automation_enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)


class Channel(Base):
    """Monitored public YouTube channel."""

    __tablename__ = "channels"

    id: Mapped[int] = mapped_column(primary_key=True)
    youtube_channel_id: Mapped[str] = mapped_column(
        String(64), unique=True, nullable=False, index=True
    )
    resolved_name: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    monitoring_started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    custom_generation_prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    custom_tones: Mapped[list[dict[str, str]] | None] = mapped_column(JSONB, nullable=True)
    auto_reply_enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    shorts_comments_enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    automation_enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    subscription: Mapped["Subscription | None"] = relationship(
        back_populates="channel",
        uselist=False,
        cascade="all, delete-orphan",
    )
    videos: Mapped[list["Video"]] = relationship(
        back_populates="channel",
        cascade="all, delete-orphan",
    )


class Subscription(Base):
    """WebSub hub subscription state for a monitored channel."""

    __tablename__ = "subscriptions"

    id: Mapped[int] = mapped_column(primary_key=True)
    channel_id: Mapped[int] = mapped_column(
        ForeignKey("channels.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    topic_url: Mapped[str] = mapped_column(String(512), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    pending_mode: Mapped[str | None] = mapped_column(String(32), nullable=True)
    pending_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    hub_secret: Mapped[str | None] = mapped_column(String(128), nullable=True)
    lease_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    next_renewal_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    last_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    channel: Mapped[Channel] = relationship(back_populates="subscription")


class Video(Base):
    """Detected YouTube upload and its processing state."""

    __tablename__ = "videos"
    __table_args__ = (UniqueConstraint("id", "channel_id", name="uq_videos_id_channel"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    youtube_video_id: Mapped[str] = mapped_column(
        String(32), unique=True, nullable=False, index=True
    )
    channel_id: Mapped[int] = mapped_column(
        ForeignKey("channels.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title: Mapped[str | None] = mapped_column(String(500), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    channel_title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    view_count: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_short: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    context_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        index=True,
    )
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    processing_state: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending", index=True
    )
    status_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    replacement_used: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    next_retry_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    channel: Mapped[Channel] = relationship(back_populates="videos")
    comments: Mapped[list["Comment"]] = relationship(
        back_populates="video",
        cascade="all, delete-orphan",
    )


class WorkspaceVideo(Base):
    """Durable processing and generation state for one video's follower."""

    __tablename__ = "workspace_videos"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "channel_id"],
            ["workspace_follows.workspace_id", "workspace_follows.channel_id"],
            name="fk_workspace_videos_follow",
        ),
        ForeignKeyConstraint(
            ["video_id", "channel_id"],
            ["videos.id", "videos.channel_id"],
            name="fk_workspace_videos_source",
        ),
        Index("ix_workspace_videos_work", "processing_state", "next_retry_at", "detected_at"),
    )

    workspace_id: Mapped[int] = mapped_column(primary_key=True)
    video_id: Mapped[int] = mapped_column(primary_key=True)
    channel_id: Mapped[int] = mapped_column()
    context_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    processing_state: Mapped[str] = mapped_column(String(32), server_default="pending")
    status_reason: Mapped[str | None] = mapped_column(Text)
    retry_count: Mapped[int] = mapped_column(Integer, server_default="0")
    replacement_used: Mapped[bool] = mapped_column(Boolean, server_default="false")
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# A comment row holds its reservation until cancellation, definite failure or reconciliation.
_WORKSPACE_RESERVATION = (
    "workspace_id IS NOT NULL AND state IN ('scheduled', 'publishing', 'uncertain', 'posted')"
)


class Comment(Base):
    """Generated or edited comment draft version for a video."""

    __tablename__ = "comments"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "video_id"],
            ["workspace_videos.workspace_id", "workspace_videos.video_id"],
            name="fk_comments_workspace_video",
        ),
        CheckConstraint(
            f"NOT ({_WORKSPACE_RESERVATION}) OR posting_channel_id IS NOT NULL",
            name="ck_comments_workspace_reservation_identity",
        ),
        Index("ix_comments_workspace_video", "workspace_id", "video_id"),
        Index(
            "uq_comments_workspace_video_reservation",
            "workspace_id",
            "video_id",
            unique=True,
            postgresql_where=text(_WORKSPACE_RESERVATION),
        ),
        Index(
            "uq_comments_identity_video_reservation",
            "posting_channel_id",
            "video_id",
            unique=True,
            postgresql_where=text(_WORKSPACE_RESERVATION),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # Legacy rows stay unassigned until the owner migration.
    workspace_id: Mapped[int | None] = mapped_column(Integer)
    video_id: Mapped[int] = mapped_column(
        ForeignKey("videos.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tone: Mapped[str] = mapped_column(String(32), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    relevance_score: Mapped[int] = mapped_column(Integer, nullable=False)
    originality_score: Mapped[int] = mapped_column(Integer, nullable=False)
    engagement_score: Mapped[int] = mapped_column(Integer, nullable=False)
    naturalness_score: Mapped[int] = mapped_column(Integer, nullable=False)
    rank_score: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending_review", index=True
    )
    is_initial: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_text: Mapped[str | None] = mapped_column(Text)
    confirmed_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    publish_revision: Mapped[int] = mapped_column(Integer, server_default="0")
    posting_authorization_version: Mapped[UUID | None] = mapped_column()
    posting_channel_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    posting_identity: Mapped[str | None] = mapped_column(String(255), nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    in_flight_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    youtube_comment_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    video: Mapped[Video] = relationship(back_populates="comments")
    replies: Mapped[list["CommentReply"]] = relationship(
        back_populates="comment",
        cascade="all, delete-orphan",
        order_by="CommentReply.published_at.asc(), CommentReply.id.asc()",
    )


class CommentReply(Base):
    """Reply received on one of our posted YouTube comments."""

    __tablename__ = "comment_replies"

    id: Mapped[int] = mapped_column(primary_key=True)
    comment_id: Mapped[int] = mapped_column(
        ForeignKey("comments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    youtube_reply_id: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    author_display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    author_channel_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    comment: Mapped[Comment] = relationship(back_populates="replies")


class YouTubeOAuthAttempt(Base):
    """Latest Google connection attempt for a signed-in owner."""

    __tablename__ = "youtube_oauth_attempts"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    workspace_id: Mapped[int | None] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE")
    )
    state_digest: Mapped[str] = mapped_column(String(64))
    session_digest: Mapped[str] = mapped_column(String(64))
    encrypted_verifier: Mapped[str | None] = mapped_column(Text)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class OAuthAccount(Base):
    """Optional connected Google/YouTube publishing account."""

    __tablename__ = "oauth_accounts"
    __table_args__ = (
        Index(
            "uq_oauth_accounts_workspace_posting_channel",
            "posting_channel_id",
            unique=True,
            postgresql_where=text("workspace_id IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int | None] = mapped_column(ForeignKey("workspaces.id"), unique=True)
    authorization_version: Mapped[UUID] = mapped_column(server_default=text("gen_random_uuid()"))
    posting_channel_id: Mapped[str] = mapped_column(String(64), nullable=False)
    posting_channel_name: Mapped[str] = mapped_column(String(255), nullable=False)
    encrypted_access_token: Mapped[str] = mapped_column(Text, nullable=False)
    encrypted_refresh_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    token_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    publishing_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class TelegramBinding(Base):
    """One bot and one verified private Telegram chat for a workspace."""

    __tablename__ = "telegram_bindings"

    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True
    )
    bot_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    bot_username: Mapped[str] = mapped_column(String(32))
    encrypted_token: Mapped[str] = mapped_column(Text)
    webhook_id: Mapped[UUID] = mapped_column(unique=True)
    webhook_secret_digest: Mapped[str] = mapped_column(String(64))
    review_callbacks_enabled: Mapped[bool] = mapped_column(Boolean, server_default="false")
    pairing_id: Mapped[UUID | None] = mapped_column()
    pairing_code_digest: Mapped[str | None] = mapped_column(String(64))
    pairing_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    chat_id: Mapped[int | None] = mapped_column(BigInteger)
    chat_label: Mapped[str | None] = mapped_column(String(160))
    chat_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    draft_alerts: Mapped[bool] = mapped_column(Boolean, server_default="true")
    reply_alerts: Mapped[bool] = mapped_column(Boolean, server_default="true")
    last_test_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)


class TelegramAlert(Base):
    """Pending delivery for the exact chat accepted when the event occurred."""

    __tablename__ = "telegram_alerts"
    __table_args__ = (Index("ix_telegram_alerts_due_at", "due_at"),)

    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True
    )
    kind: Mapped[str] = mapped_column(String(8), primary_key=True)
    target_id: Mapped[int] = mapped_column(primary_key=True)
    webhook_id: Mapped[UUID] = mapped_column()
    chat_id: Mapped[int] = mapped_column(BigInteger)
    chat_confirmed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")


class TelegramUpdate(Base):
    """Authenticated update IDs already handled by a workspace webhook."""

    __tablename__ = "telegram_updates"
    __table_args__ = (Index("ix_telegram_updates_received_at", "received_at"),)

    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("telegram_bindings.workspace_id", ondelete="CASCADE"), primary_key=True
    )
    webhook_id: Mapped[UUID] = mapped_column(primary_key=True)
    update_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class AppSettings(Base):
    """Singleton runtime automation and polling configuration."""

    __tablename__ = "app_settings"

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int | None] = mapped_column(ForeignKey("workspaces.id"), unique=True)
    reply_polling_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    reply_check_interval_seconds: Mapped[int] = mapped_column(
        Integer, nullable=False, default=300, server_default="300"
    )
    last_reply_poll_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    publish_delay_seconds: Mapped[int] = mapped_column(
        Integer, nullable=False, default=60, server_default="60"
    )
    auto_reply_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    auto_like_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    shorts_comments_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    automation_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    comment_language: Mapped[str] = mapped_column(
        String(16), nullable=False, default="english", server_default="english"
    )
    suggested_comment_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=5, server_default="5"
    )
    custom_generation_prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    custom_tones: Mapped[list[dict[str, str]] | None] = mapped_column(JSONB, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class InboxComment(Base):
    """Synced viewer top-level comment on a connected channel's own YouTube video."""

    __tablename__ = "inbox_comments"
    __table_args__ = (
        Index(
            "uq_inbox_comments_workspace_yt",
            "workspace_id",
            "youtube_comment_id",
            unique=True,
            postgresql_where=text("workspace_id IS NOT NULL"),
        ),
        Index(
            "uq_inbox_comments_legacy_yt",
            "youtube_comment_id",
            unique=True,
            postgresql_where=text("workspace_id IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int | None] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True, index=True
    )
    posting_channel_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    youtube_comment_id: Mapped[str] = mapped_column(String(128), nullable=False)
    youtube_video_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    video_title: Mapped[str | None] = mapped_column(String(500), nullable=True)
    video_published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    video_view_count: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    video_comment_count: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    video_duration: Mapped[str | None] = mapped_column(String(32), nullable=True)
    author_display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    author_channel_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    like_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    total_reply_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    thread_replies_json: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    intent: Mapped[str] = mapped_column(
        String(32), nullable=False, default="discussion", server_default="discussion"
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="needs_reply", server_default="needs_reply", index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    drafts: Mapped[list["InboxReplyDraft"]] = relationship(
        back_populates="inbox_comment",
        cascade="all, delete-orphan",
        order_by="InboxReplyDraft.quality_score.desc(), InboxReplyDraft.id.asc()",
    )


class InboxReplyDraft(Base):
    """AI-generated or custom reply draft attached to an InboxComment."""

    __tablename__ = "inbox_reply_drafts"

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int | None] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True, index=True
    )
    inbox_comment_id: Mapped[int] = mapped_column(
        ForeignKey("inbox_comments.id", ondelete="CASCADE"), nullable=False, index=True
    )
    tone: Mapped[str] = mapped_column(String(32), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    quality_score: Mapped[int] = mapped_column(
        Integer, nullable=False, default=85, server_default="85"
    )
    state: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="pending_review",
        server_default="pending_review",
        index=True,
    )
    is_initial: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    posted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    posting_channel_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    posting_identity: Mapped[str | None] = mapped_column(String(255), nullable=True)
    youtube_reply_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    inbox_comment: Mapped[InboxComment] = relationship(back_populates="drafts")


class GoogleLoginIdentity(Base):
    """Google OpenID subject linked to an application account."""

    __tablename__ = "google_login_identities"
    subject: Mapped[str] = mapped_column(String(255), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)


class GoogleLoginAttempt(Base):
    """Short-lived, single-use browser-bound OpenID authorization attempt."""

    __tablename__ = "google_login_attempts"
    state_digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    browser_digest: Mapped[str] = mapped_column(String(64))
    encrypted_verifier: Mapped[str | None] = mapped_column(Text)
    nonce: Mapped[str] = mapped_column(String(64))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    session_digest: Mapped[str | None] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
