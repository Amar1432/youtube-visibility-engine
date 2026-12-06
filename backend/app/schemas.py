import re
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

_EMAIL = re.compile(
    r"[a-z0-9_+%'-]+(?:\.[a-z0-9_+%'-]+)*@"
    r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}",
    re.ASCII,
)


class EmailRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        email = value.strip().lower()
        if len(email.split("@", 1)[0]) > 64 or not _EMAIL.fullmatch(email):
            raise ValueError("Invalid email address")
        return email


class LoginRequest(BaseModel):
    """Credentials for a legacy username or verified email."""

    username: str | None = Field(default=None, min_length=1, max_length=64)
    email: str | None = Field(default=None, min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=128)

    @model_validator(mode="after")
    def validate_identity(self) -> "LoginRequest":
        if (self.username is None) == (self.email is None):
            raise ValueError("Specify either username or email")
        if self.email is not None:
            self.email = EmailRequest.normalize_email(self.email)
        return self


class AccountTokenRequest(BaseModel):
    token: str = Field(min_length=43, max_length=43, pattern=r"^[A-Za-z0-9_-]+$")


class PasswordConfirmation(AccountTokenRequest):
    password: str = Field(min_length=12, max_length=128)


class LoginResponse(BaseModel):
    """Response returned on successful login."""

    id: int
    username: str
    csrf_token: str


class UserResponse(BaseModel):
    """Authenticated account profile and setup context."""

    id: int
    username: str
    workspace_id: int | None
    can_enroll_email: bool


class StatusResponse(BaseModel):
    """Generic status response."""

    status: str


class SubscriptionResponse(BaseModel):
    """WebSub subscription status for a channel."""

    status: str
    lease_expires_at: datetime | None
    next_renewal_at: datetime | None
    last_error: str | None


class ChannelCreate(BaseModel):
    """Payload to start monitoring a public YouTube channel."""

    youtube_channel_id: str = Field(min_length=1, max_length=255)
    display_name: str | None = Field(default=None, max_length=255)
    category: str = Field(default="", max_length=100)
    monitoring_started_at: datetime | None = None


class ChannelUpdate(BaseModel):
    """Editable channel label and category."""

    display_name: str | None = Field(default=None, min_length=1, max_length=255)
    category: str | None = Field(default=None, max_length=100)


class ChannelResponse(BaseModel):
    """Monitored channel with its WebSub subscription state."""

    id: int
    youtube_channel_id: str
    resolved_name: str
    display_name: str
    category: str
    monitoring_started_at: datetime
    is_active: bool
    subscription: SubscriptionResponse | None
    metadata_retry_at: datetime | None = None


class VideoResponse(BaseModel):
    """Detected video with metadata and processing status."""

    id: int
    youtube_video_id: str
    channel_id: int
    youtube_channel_id: str
    channel_name: str
    video_url: str
    title: str | None
    description: str | None
    channel_title: str | None
    published_at: datetime | None
    view_count: int | None
    detected_at: datetime
    ready_at: datetime | None
    processing_state: str
    status_reason: str | None
    retry_count: int
    next_retry_at: datetime | None
    last_error: str | None


class CommentReplyResponse(BaseModel):
    """Reply received on one of our posted YouTube comments."""

    id: int
    comment_id: int
    youtube_reply_id: str
    author_display_name: str
    author_channel_id: str | None
    text: str
    published_at: datetime | None
    created_at: datetime


class CommentResponse(BaseModel):
    """Comment draft version with scores and review/publish state."""

    id: int
    video_id: int
    tone: str
    text: str
    relevance_score: int
    originality_score: int
    engagement_score: int
    naturalness_score: int
    rank_score: int
    state: str
    is_initial: bool
    created_at: datetime
    approved_at: datetime | None
    posting_identity: str | None
    posting_channel_id: str | None = None
    due_at: datetime | None
    posted_at: datetime | None
    youtube_comment_id: str | None
    last_error: str | None
    replies: list[CommentReplyResponse] = []


class CommentGroupResponse(BaseModel):
    """Approval Queue group for a single video and its active draft alternatives."""

    video_id: int
    youtube_video_id: str
    video_url: str
    title: str | None
    description: str | None
    channel_id: int
    youtube_channel_id: str
    channel_name: str
    published_at: datetime | None
    view_count: int | None
    detected_at: datetime
    ready_at: datetime | None
    processing_state: str
    context_json: dict[str, Any] | None
    comments: list[CommentResponse]


class CommentEditRequest(BaseModel):
    """Revised comment text from the admin."""

    text: str = Field(min_length=1, max_length=2000)


class AnalyticsResponse(BaseModel):
    """Dashboard counts for the requested Asia/Kolkata period."""

    period: str
    active_subscriptions: int
    videos_detected: int
    comments_generated: int
    comments_approved: int
    comments_posted: int


class SettingsResponse(BaseModel):
    """Publishing account connection, automation, and polling state."""

    connected: bool
    posting_channel_id: str | None
    posting_channel_name: str | None
    publishing_enabled: bool
    daily_publish_limit: int
    daily_used_count: int
    reply_polling_enabled: bool
    reply_check_interval_seconds: int
    publish_delay_seconds: int
    auto_reply_enabled: bool
    auto_like_enabled: bool
    comment_language: str
    suggested_comment_count: int
    custom_generation_prompt: str | None
    default_generation_prompt: str


class SettingsUpdateRequest(BaseModel):
    """Update publishing switch, automation toggles, or polling/delay intervals."""

    publishing_enabled: bool | None = None
    reply_polling_enabled: bool | None = None
    reply_check_interval_seconds: int | None = Field(default=None, ge=60, le=86400)
    publish_delay_seconds: int | None = Field(default=None, ge=30, le=300)
    auto_reply_enabled: bool | None = None
    auto_like_enabled: bool | None = None
    comment_language: Literal["english", "hindi", "hinglish"] | None = None
    suggested_comment_count: int | None = Field(default=None, ge=1, le=5)
    custom_generation_prompt: str | None = Field(default=None, max_length=20000)


class PublishPreviewResponse(BaseModel):
    confirmation: str
    text: str
    youtube_video_id: str
    video_title: str | None
    posting_channel_id: str
    posting_channel_name: str


class PublishCommentRequest(BaseModel):
    """Explicit confirmation to schedule an approved comment for publishing."""

    delay_seconds: int = Field(default=60, ge=30, le=300)
    confirmation: str | None = Field(default=None, max_length=2048)


class RecoverCommentRequest(BaseModel):
    """Manual recovery action for an uncertain send."""

    outcome: str = Field(pattern="^(verified_posted|confirmed_not_sent|inconclusive)$")
    youtube_comment_id: str | None = Field(default=None, max_length=128)


class CustomCommentCreate(BaseModel):
    """Admin-authored custom comment for a monitored video."""

    video_id: int
    text: str = Field(min_length=1, max_length=2000)


class CommentReportSummary(BaseModel):
    """Summary counts for filtered comment reports."""

    total: int
    pending_review: int
    approved: int
    scheduled: int
    posted: int
    rejected: int
    failed: int
    uncertain: int


class CommentReportItem(BaseModel):
    """Single comment row in the channel-filtered report."""

    id: int
    video_id: int
    youtube_video_id: str
    video_title: str | None
    video_url: str
    channel_id: int
    channel_name: str
    tone: str
    text: str
    rank_score: int
    state: str
    created_at: datetime
    approved_at: datetime | None
    posted_at: datetime | None
    youtube_comment_id: str | None
    last_error: str | None
    replies: list[CommentReplyResponse] = []


class CommentReportResponse(BaseModel):
    """Channel-filtered comment report payload."""

    summary: CommentReportSummary
    items: list[CommentReportItem]


class CheckRepliesResponse(BaseModel):
    """Result of syncing replies for posted YouTube comments."""

    checked_comments: int
    new_replies: int
