from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    """Credentials payload for admin login."""

    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class LoginResponse(BaseModel):
    """Response returned on successful login."""

    id: int
    username: str
    csrf_token: str


class UserResponse(BaseModel):
    """Authenticated admin profile."""

    id: int
    username: str


class StatusResponse(BaseModel):
    """Generic status response."""

    status: str
