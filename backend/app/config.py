from functools import lru_cache

from pydantic import field_validator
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
    jwt_expire_minutes: int = 15

    cookie_secure: bool | None = None
    access_cookie_name: str = "yve_access_token"
    csrf_cookie_name: str = "yve_csrf_token"

    db_pool_size: int = 5
    db_max_overflow: int = 2

    login_rate_limit_max_attempts: int = 5
    login_rate_limit_window_seconds: int = 60

    admin_username: str = "admin"
    admin_password: str | None = None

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
