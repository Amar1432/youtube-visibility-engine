from functools import lru_cache

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application configuration loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    public_base_url: str = "http://localhost:8000"
    database_url: str
    jwt_secret: str
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = Field(default=240, ge=1)
    jwt_refresh_expire_days: int = Field(default=30, ge=1)

    cookie_secure: bool | None = None
    access_cookie_name: str = "yve_access_token"
    refresh_cookie_name: str = "yve_refresh_token"
    csrf_cookie_name: str = "yve_csrf_token"

    db_pool_size: int = 5
    db_max_overflow: int = 2

    login_rate_limit_max_attempts: int = 5
    login_rate_limit_window_seconds: int = 60

    admin_username: str = "admin"
    admin_password: str | None = None

    youtube_api_key: str = ""
    youtube_api_base_url: str = "https://www.googleapis.com/youtube/v3"

    gemini_api_key: str = ""
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai"
    gemini_model: str = "gemini-4-hydrogen"
    gemini_reasoning_effort: str = "low"

    nebius_api_key: str = ""
    nebius_base_url: str = "https://api.tokenfactory.nebius.com/v1"
    nebius_model: str = "deepseek-ai/DeepSeek-V4.1-Flash-1017"
    recent_comments_comparison_limit: int = 50

    transcript_fetch_enabled: bool = False
    registration_enabled: bool = False
    max_active_accounts: int = Field(default=50, ge=1)
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: SecretStr = SecretStr("")
    smtp_from: str = ""

    token_encryption_key: str = ""
    google_client_id: str = ""
    google_client_secret: str = ""
    daily_publish_limit: int = 20
    global_daily_publish_limit: int = Field(default=100, ge=1)
    publish_default_delay_seconds: int = 60

    websub_hub_url: str = "https://pubsubhubbub.appspot.com/subscribe"
    websub_lease_seconds: int = 432000
    websub_webhook_max_bytes: int = 262144
    websub_require_signature: bool = True

    workspace_follow_limit: int = Field(default=20, ge=1)
    max_monitored_channels: int = Field(default=200, ge=1)
    workspace_daily_generation_limit: int = Field(default=30, ge=1)
    global_daily_generation_limit: int = Field(default=250, ge=1)
    video_metadata_batch_size: int = Field(default=10, ge=1, le=100)
    video_generation_batch_size: int = Field(default=2, ge=1, le=20)
    video_worker_interval_seconds: int = 10
    video_max_retries: int = 5
    video_retry_base_seconds: int = 30
    reply_check_interval_seconds: int = 300
    renewal_check_interval_seconds: int = 86400
    cleanup_interval_seconds: int = 86400
    retry_detail_retention_days: int = 7
    youtube_data_retention_days: int = 30
    closed_account_retention_days: int = Field(default=30, ge=1)
    support_contact: str = ""
    enable_scheduler: bool = True

    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    telegram_webhook_secret: str = ""

    @field_validator("jwt_secret")
    @classmethod
    def validate_jwt_secret(cls, value: str) -> str:
        if len(value.strip()) < 16:
            raise ValueError("JWT_SECRET must be at least 16 characters")
        return value

    @property
    def is_cookie_secure(self) -> bool:
        if self.cookie_secure is not None:
            return self.cookie_secure
        return self.public_base_url.lower().startswith("https://")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()  # type: ignore[call-arg]
