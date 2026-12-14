import re
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.services.comment_checks import (
    DEFAULT_TONE_DEFINITIONS,
    is_valid_tone_name,
    normalize_tone_name,
)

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
    """Response returned on successful login or token refresh."""

    id: int
    username: str
    csrf_token: str
    expires_in: int


class UserResponse(BaseModel):
    """Authenticated account profile and setup context."""

    id: int
    username: str
    workspace_id: int | None
    can_enroll_email: bool
    is_superadmin: bool = False


class StatusResponse(BaseModel):
    """Generic status response."""

    status: str


class SubscriptionResponse(BaseModel):
    """WebSub subscription status for a channel."""

    status: str
    lease_expires_at: datetime | None
    next_renewal_at: datetime | None
    last_error: str | None


class CustomToneItem(BaseModel):
    """User-defined comment tone label and optional generation guidance."""

    name: str = Field(min_length=1, max_length=32)
    description: str = Field(default="", max_length=300)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        cleaned = normalize_tone_name(value)
        if not is_valid_tone_name(cleaned):
            raise ValueError(
                "Tone name must be 1–32 characters using letters, numbers, "
                "spaces, hyphens, or underscores."
            )
        return cleaned

    @field_validator("description")
    @classmethod
    def validate_description(cls, value: str) -> str:
        return " ".join(value.split())[:300]


class PromptIssueResponse(BaseModel):
    id: str
    code: str
    severity: Literal["error", "warning"]
    title: str
    message: str
    suggestions: list[str]
    matched_text: str | None = None
    start: int | None = None
    end: int | None = None
    auto_fixable: bool = False
    fix_label: str | None = None


class PromptReviewResponse(BaseModel):
    can_save: bool
    summary: str
    issues: list[str]
    items: list[PromptIssueResponse]


class PromptReviewRequest(BaseModel):
    custom_generation_prompt: str | None = None
    custom_tones: list[CustomToneItem] | None = Field(default=None, max_length=10)


class PromptAutoFixRequest(BaseModel):
    custom_generation_prompt: str | None = None
    issue_id: str | None = Field(default=None, max_length=100)
    custom_tones: list[CustomToneItem] | None = Field(default=None, max_length=10)


class PromptAutoFixResponse(BaseModel):
    fixed_prompt: str
    applied_count: int
    applied_fixes: list[dict[str, str]]
    review: PromptReviewResponse


class ChannelCreate(BaseModel):
    """Payload to start monitoring a public YouTube channel."""

    youtube_channel_id: str = Field(min_length=1, max_length=255)
    display_name: str | None = Field(default=None, max_length=255)
    category: str = Field(default="", max_length=100)
    monitoring_started_at: datetime | None = None
    custom_generation_prompt: str | None = Field(default=None, max_length=20000)
    custom_tones: list[CustomToneItem] | None = Field(default=None, max_length=10)
    auto_reply_enabled: bool | None = None
    shorts_comments_enabled: bool | None = None
    automation_enabled: bool | None = None


class ChannelUpdate(BaseModel):
    """Editable channel label, category, and per-channel automation overrides."""

    display_name: str | None = Field(default=None, min_length=1, max_length=255)
    category: str | None = Field(default=None, max_length=100)
    custom_generation_prompt: str | None = Field(default=None, max_length=20000)
    custom_tones: list[CustomToneItem] | None = Field(default=None, max_length=10)
    auto_reply_enabled: bool | None = None
    shorts_comments_enabled: bool | None = None
    automation_enabled: bool | None = None


class ChannelPromptTest(BaseModel):
    video_url: str = Field(min_length=1, max_length=2048)
    custom_generation_prompt: str | None = Field(default=None, max_length=20000)
    custom_tones: list[CustomToneItem] | None = Field(default=None, max_length=10)


class ChannelResponse(BaseModel):
    """Monitored channel with its WebSub subscription state."""

    id: int
    youtube_channel_id: str
    resolved_name: str
    display_name: str
    category: str
    monitoring_started_at: datetime
    is_active: bool
    custom_generation_prompt: str | None = None
    custom_tones: list[CustomToneItem] | None = None
    auto_reply_enabled: bool | None = None
    shorts_comments_enabled: bool | None = None
    automation_enabled: bool | None = None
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
    is_short: bool = False
    detected_at: datetime
    ready_at: datetime | None
    processing_state: str
    status_reason: str | None
    retry_count: int
    next_retry_at: datetime | None
    last_error: str | None


class CommentReplyCreateRequest(BaseModel):
    """Reply text to publish under a posted YouTube comment thread."""

    text: str = Field(min_length=1, max_length=2000)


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
    is_short: bool = False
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
    daily_generation_limit: int = 30
    daily_generation_used: int = 0
    follow_limit: int = 20
    active_follows_count: int = 0
    reply_polling_enabled: bool
    reply_check_interval_seconds: int
    publish_delay_seconds: int
    auto_reply_enabled: bool
    auto_like_enabled: bool
    shorts_comments_enabled: bool = True
    automation_enabled: bool = True
    comment_language: str
    suggested_comment_count: int
    custom_generation_prompt: str | None
    default_generation_prompt: str
    custom_tones: list[CustomToneItem] | None = None
    default_tones: list[CustomToneItem] = Field(
        default_factory=lambda: [CustomToneItem(**item) for item in DEFAULT_TONE_DEFINITIONS]
    )


class SettingsUpdateRequest(BaseModel):
    """Update publishing switch, automation toggles, or polling/delay intervals."""

    publishing_enabled: bool | None = None
    reply_polling_enabled: bool | None = None
    reply_check_interval_seconds: int | None = Field(default=None, ge=60, le=86400)
    publish_delay_seconds: int | None = Field(default=None, ge=30, le=300)
    auto_reply_enabled: bool | None = None
    auto_like_enabled: bool | None = None
    shorts_comments_enabled: bool | None = None
    automation_enabled: bool | None = None
    comment_language: Literal["english", "hindi", "hinglish"] | None = None
    suggested_comment_count: int | None = Field(default=None, ge=1, le=5)
    custom_generation_prompt: str | None = Field(default=None, max_length=20000)
    custom_tones: list[CustomToneItem] | None = Field(default=None, max_length=10)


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
    posting_channel_id: str | None = None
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


class AdminPlatformLimitsResponse(BaseModel):
    """Effective global limits and live service usage counts for the superadmin."""

    transcript_enabled: bool

    registration_enabled: bool
    max_active_accounts: int
    max_monitored_channels: int
    workspace_follow_limit: int
    workspace_daily_generation_limit: int
    global_daily_generation_limit: int
    daily_publish_limit: int
    global_daily_publish_limit: int
    active_accounts_count: int
    monitored_channels_count: int
    global_generation_used_today: int
    global_publish_used_today: int


class AdminPlatformLimitsUpdate(BaseModel):
    """Superadmin updates to global defaults (null clears an override back to env default)."""

    transcript_enabled: bool | None = None

    registration_enabled: bool | None = None
    max_active_accounts: int | None = Field(default=None, ge=1, le=100000)
    max_monitored_channels: int | None = Field(default=None, ge=1, le=100000)
    workspace_follow_limit: int | None = Field(default=None, ge=1, le=10000)
    workspace_daily_generation_limit: int | None = Field(default=None, ge=1, le=100000)
    global_daily_generation_limit: int | None = Field(default=None, ge=1, le=1000000)
    daily_publish_limit: int | None = Field(default=None, ge=1, le=10000)
    global_daily_publish_limit: int | None = Field(default=None, ge=1, le=1000000)


class AdminUserItem(BaseModel):
    """Non-sensitive account, workspace usage, and effective limit summary."""

    id: int
    email: str | None
    username: str | None
    is_active: bool
    is_superadmin: bool
    email_verified_at: datetime | None
    closed_at: datetime | None
    created_at: datetime
    workspace_id: int | None
    active_follows_count: int
    transcript_enabled_override: bool | None
    effective_transcript_enabled: bool
    follow_limit_override: int | None
    effective_follow_limit: int
    generation_used_today: int
    daily_generation_limit_override: int | None
    effective_daily_generation_limit: int
    publish_used_today: int
    daily_publish_limit_override: int | None
    effective_daily_publish_limit: int
    oauth_connected: bool
    telegram_connected: bool
    automation_enabled: bool = True


class AdminUserCreateRequest(BaseModel):
    """Superadmin user creation request with explicit or generated password."""

    email: str = Field(min_length=3, max_length=254)
    password: str | None = Field(default=None, min_length=12, max_length=128)
    generate_password: bool = False

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return EmailRequest.normalize_email(value)

    @model_validator(mode="after")
    def validate_password_mode(self) -> "AdminUserCreateRequest":
        if self.generate_password and self.password is not None:
            raise ValueError("Specify either password or generate_password, not both")
        if not self.generate_password and not self.password:
            raise ValueError("Password is required unless generate_password is true")
        return self


class AdminUserCreatedResponse(BaseModel):
    """Created account summary plus optional one-time generated password."""

    user: AdminUserItem
    generated_password: str | None = None


class AdminUserUpdateRequest(BaseModel):
    """Superadmin updates to a user's email or active status."""

    email: str | None = Field(default=None, min_length=3, max_length=254)
    is_active: bool | None = None

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return EmailRequest.normalize_email(value)


class AdminPasswordResetRequest(BaseModel):
    """Superadmin password reset via explicit password, generated password, or email link."""

    password: str | None = Field(default=None, min_length=12, max_length=128)
    generate_password: bool = False
    send_reset_email: bool = False

    @model_validator(mode="after")
    def validate_reset_mode(self) -> "AdminPasswordResetRequest":
        modes = int(self.password is not None) + int(self.generate_password) + int(
            self.send_reset_email
        )
        if modes != 1:
            raise ValueError(
                "Specify exactly one of password, generate_password, or send_reset_email"
            )
        return self


class AdminPasswordResetResponse(BaseModel):
    """Password reset status with optional one-time generated password."""

    status: str
    generated_password: str | None = None


class AdminWorkspaceLimitsUpdate(BaseModel):
    """Per-workspace limit overrides (null clears an override back to global default)."""

    transcript_enabled: bool | None = None
    automation_enabled: bool | None = None

    follow_limit: int | None = Field(default=None, ge=1, le=10000)
    daily_generation_limit: int | None = Field(default=None, ge=1, le=100000)
    daily_publish_limit: int | None = Field(default=None, ge=1, le=10000)


class InboxThreadReplyItem(BaseModel):
    """Existing viewer or creator reply synced on a Comment Inbox thread."""

    youtube_reply_id: str
    author_display_name: str
    author_channel_id: str | None = None
    text: str
    published_at: datetime | None = None


class InboxReplyDraftResponse(BaseModel):
    """AI-generated or custom reply alternative for a viewer comment."""

    id: int
    inbox_comment_id: int
    tone: str
    text: str
    quality_score: int
    state: str
    is_initial: bool
    approved_at: datetime | None = None
    posted_at: datetime | None = None
    posting_channel_id: str | None = None
    posting_identity: str | None = None
    youtube_reply_id: str | None = None
    last_error: str | None = None
    created_at: datetime


class InboxCommentResponse(BaseModel):
    """Viewer comment on one of the connected channel's videos."""

    id: int
    posting_channel_id: str
    youtube_comment_id: str
    youtube_video_id: str
    video_title: str | None = None
    video_url: str
    video_published_at: datetime | None = None
    video_view_count: int | None = None
    video_comment_count: int | None = None
    video_duration: str | None = None
    author_display_name: str
    author_channel_id: str | None = None
    text: str
    like_count: int
    total_reply_count: int
    thread_replies: list[InboxThreadReplyItem] = []
    published_at: datetime | None = None
    intent: str
    status: str
    drafts: list[InboxReplyDraftResponse] = []
    created_at: datetime


class InboxVideoFilterItem(BaseModel):
    """Distinct creator video represented in Comment Inbox filter dropdown."""

    youtube_video_id: str
    video_title: str | None = None
    comment_count: int


class InboxChannelStatus(BaseModel):
    """Connected channel and publishing capacity for Comment Inbox."""

    connected: bool
    posting_channel_id: str | None = None
    posting_channel_name: str | None = None
    publishing_enabled: bool
    daily_publish_limit: int
    daily_used_count: int


class InboxSummary(BaseModel):
    """Counts across inbox statuses for header badge and sidebar."""

    total: int
    unreplied_count: int
    needs_reply: int
    draft_ready: int
    approved: int
    replied: int
    ignored: int


class InboxListResponse(BaseModel):
    """Full Comment Inbox payload with summary, channel status, videos filter, and items."""

    summary: InboxSummary
    channel: InboxChannelStatus
    videos: list[InboxVideoFilterItem]
    items: list[InboxCommentResponse]


class InboxSyncResponse(BaseModel):
    """Result of syncing viewer comments from the creator's YouTube channel."""

    synced_comments: int
    new_comments: int
    updated_comments: int


class InboxGenerateDraftsRequest(BaseModel):
    """Request to generate AI reply drafts for an inbox viewer comment."""

    tone: Literal["helpful", "concise", "technical"] = "helpful"


class InboxCustomDraftRequest(BaseModel):
    """Save a custom creator reply draft (marked approved for explicit publishing)."""

    text: str = Field(min_length=1, max_length=2000)


class InboxIgnoreRequest(BaseModel):
    """Set or unset ignored status on a viewer comment."""

    ignored: bool = True


class InboxMarkIgnoredRequest(BaseModel):
    """Optional filter scope when ignoring all open inbox comments."""

    video_id: str | None = Field(default=None, max_length=32)
    intent: str | None = Field(default=None, max_length=32)
    q: str | None = Field(default=None, max_length=200)


class InboxMarkIgnoredResponse(BaseModel):
    """Number of open viewer comments marked as ignored."""

    ignored_count: int


class InboxPublishPreviewResponse(BaseModel):
    """Explicit confirmation payload required before publishing an inbox reply."""

    confirmation: str
    inbox_comment_id: int
    draft_id: int | None = None
    text: str
    author_display_name: str
    youtube_video_id: str
    video_title: str | None = None
    posting_channel_id: str
    posting_channel_name: str


class InboxPublishReplyRequest(BaseModel):
    """Explicit confirmation request to post a reply under a viewer's comment thread."""

    draft_id: int | None = Field(default=None, ge=1)
    text: str | None = Field(default=None, min_length=1, max_length=2000)
    confirmation: str = Field(min_length=1, max_length=2048)

    @model_validator(mode="after")
    def validate_target(self) -> "InboxPublishReplyRequest":
        if self.draft_id is None and (self.text is None or not self.text.strip()):
            raise ValueError("Specify draft_id or non-empty text")
        return self


class BulkChannelCsvRequest(BaseModel):
    """CSV payload for importing multiple monitored YouTube channels."""

    csv_text: str = Field(min_length=1, max_length=262144)


class BulkChannelRowResult(BaseModel):
    """Outcome for a single row in a bulk channel CSV import."""

    row_number: int
    input_identifier: str
    status: Literal["added", "skipped", "failed"]
    reason: str | None = None
    channel: ChannelResponse | None = None


class BulkChannelUploadResponse(BaseModel):
    """Summary and per-row outcomes from a bulk channel CSV import."""

    total_rows: int
    added_count: int
    skipped_count: int
    failed_count: int
    results: list[BulkChannelRowResult]
