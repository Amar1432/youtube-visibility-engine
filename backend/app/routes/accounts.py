"""Registration, verified email enrollment and password recovery."""

import hashlib
import logging
import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_authenticated_user, require_admin_write, require_csrf
from app.config import Settings, get_settings
from app.db import async_session_factory, get_db
from app.models import AccountLink, User, Workspace
from app.schemas import AccountTokenRequest, EmailRequest, PasswordConfirmation, StatusResponse
from app.security import LoginRateLimiter, hash_account_password, verify_password
from app.services.account_closure import close_account
from app.services.account_email import send_account_link

router = APIRouter(prefix="/auth", tags=["auth"])
logger = logging.getLogger(__name__)
account_rate_limiter = LoginRateLimiter(max_attempts=15, window_seconds=60)
Session = Annotated[AsyncSession, Depends(get_db)]
LegacyUser = Annotated[User, Depends(require_admin_write)]


def _rate_limit(request: Request) -> None:
    retry_after = account_rate_limiter.check_and_record(
        request.client.host if request.client else "unknown"
    )
    if retry_after is not None:
        raise HTTPException(
            429, "Too many account requests", headers={"Retry-After": str(retry_after)}
        )


router.dependencies.append(Depends(_rate_limit))


def _mail_settings() -> Settings:
    settings = get_settings()
    if not settings.smtp_host or not settings.smtp_from:
        raise HTTPException(503, "Account email is temporarily unavailable")
    return settings


def _registration_settings() -> Settings:
    settings = get_settings()
    if not settings.registration_enabled:
        raise HTTPException(404, "Registration is closed")
    return settings


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def _deliver_link(settings: Settings, email: str, purpose: str, token: str) -> None:
    try:
        await send_account_link(settings, email, purpose, token)
    except (OSError, ValueError):
        logger.warning("Account email delivery failed for purpose %s", purpose)
        async with async_session_factory.begin() as session:
            await session.execute(delete(AccountLink).where(AccountLink.digest == _digest(token)))


async def _issue_link(
    db: AsyncSession,
    settings: Settings,
    background: BackgroundTasks,
    *,
    purpose: str,
    email: str,
    user_id: int | None = None,
) -> None:
    now = datetime.now(UTC)
    token = secrets.token_urlsafe(32)
    values = {
        "purpose": purpose,
        "email": email,
        "user_id": user_id,
        "digest": _digest(token),
        "issued_at": now,
        "expires_at": now + timedelta(minutes=30),
    }
    query = insert(AccountLink).values(**values)
    issued = await db.scalar(
        query.on_conflict_do_update(
            index_elements=[AccountLink.purpose, AccountLink.email],
            set_=values,
            where=AccountLink.issued_at <= now - timedelta(minutes=1),
        ).returning(AccountLink.digest)
    )
    await db.commit()
    if issued is not None:
        background.add_task(_deliver_link, settings, email, purpose, token)


async def _consume_link(
    db: AsyncSession,
    token: str,
    purpose: str,
    *,
    user_id: int | None = None,
) -> AccountLink:
    query = delete(AccountLink).where(
        AccountLink.digest == _digest(token),
        AccountLink.purpose == purpose,
        AccountLink.expires_at > datetime.now(UTC),
    )
    if user_id is not None:
        query = query.where(AccountLink.user_id == user_id)
    link = await db.scalar(query.returning(AccountLink))
    if link is None:
        raise HTTPException(400, "Invalid or expired link")
    return link


async def _require_account_capacity(
    db: AsyncSession, settings: Settings, *, lock: bool = False
) -> None:
    if lock:
        await db.execute(select(func.pg_advisory_xact_lock(func.hashtext("active accounts"))))
    active_accounts = await db.scalar(
        select(func.count()).select_from(User).where(User.is_active.is_(True))
    )
    if (active_accounts or 0) >= settings.max_active_accounts:
        raise HTTPException(503, "Registration capacity reached. Please try again later.")


@router.post("/register", response_model=StatusResponse, status_code=202)
async def register(
    payload: EmailRequest, db: Session, background: BackgroundTasks
) -> StatusResponse:
    settings = _registration_settings()
    _mail_settings()
    await _require_account_capacity(db, settings)
    if await db.scalar(select(User.id).where(User.email == payload.email)) is None:
        await _issue_link(db, settings, background, purpose="register", email=payload.email)
    return StatusResponse(status="accepted")


@router.post("/register/verify", response_model=StatusResponse, status_code=201)
async def verify_registration(payload: PasswordConfirmation, db: Session) -> StatusResponse:
    settings = _registration_settings()
    await _require_account_capacity(db, settings, lock=True)
    link = await _consume_link(db, payload.token, "register")
    user_id = await db.scalar(
        insert(User)
        .values(
            email=link.email,
            email_verified_at=datetime.now(UTC),
            password_hash=await hash_account_password(payload.password),
        )
        .on_conflict_do_nothing(index_elements=[User.email])
        .returning(User.id)
    )
    if user_id is None:
        raise HTTPException(400, "Invalid or expired link")
    db.add(Workspace(owner_user_id=user_id))
    await db.commit()
    return StatusResponse(status="verified")


@router.post("/password/forgot", response_model=StatusResponse, status_code=202)
async def forgot_password(
    payload: EmailRequest, db: Session, background: BackgroundTasks
) -> StatusResponse:
    settings = _mail_settings()
    user_id = await db.scalar(
        select(User.id).where(
            User.email == payload.email,
            User.is_active.is_(True),
            User.email_verified_at.is_not(None),
        )
    )
    if user_id is not None:
        await _issue_link(
            db, settings, background, purpose="reset", email=payload.email, user_id=user_id
        )
    return StatusResponse(status="accepted")


@router.post("/password/reset", response_model=StatusResponse)
async def reset_password(payload: PasswordConfirmation, db: Session) -> StatusResponse:
    link = await _consume_link(db, payload.token, "reset")
    user_id = await db.scalar(
        update(User)
        .where(
            User.id == link.user_id,
            User.email == link.email,
            User.is_active.is_(True),
            User.email_verified_at.is_not(None),
        )
        .values(
            password_hash=await hash_account_password(payload.password),
            session_version=User.session_version + 1,
        )
        .returning(User.id)
    )
    if user_id is None:
        raise HTTPException(400, "Invalid or expired link")
    await db.commit()
    return StatusResponse(status="password_reset")


@router.post("/email/enroll", response_model=StatusResponse, status_code=202)
async def enroll_email(
    payload: EmailRequest, user: LegacyUser, db: Session, background: BackgroundTasks
) -> StatusResponse:
    settings = _mail_settings()
    workspace = await db.scalar(select(Workspace.id).where(Workspace.owner_user_id == user.id))
    if user.email is not None or workspace is None:
        raise HTTPException(409, "Email enrollment is unavailable for this account")
    if await db.scalar(select(User.id).where(User.email == payload.email)) is None:
        await _issue_link(
            db, settings, background, purpose="enroll", email=payload.email, user_id=user.id
        )
    return StatusResponse(status="accepted")


@router.post("/email/verify", response_model=StatusResponse)
async def verify_enrollment(
    payload: AccountTokenRequest, user: LegacyUser, db: Session
) -> StatusResponse:
    link = await _consume_link(db, payload.token, "enroll", user_id=user.id)
    try:
        assigned = await db.scalar(
            update(User)
            .where(User.id == user.id, User.email.is_(None))
            .values(email=link.email, email_verified_at=datetime.now(UTC))
            .returning(User.id)
        )
        if assigned is None:
            raise HTTPException(400, "Invalid or expired link")
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(400, "Invalid or expired link") from exc
    return StatusResponse(status="verified")


class NoticesResponse(BaseModel):
    support_contact: str
    retry_detail_retention_days: int
    youtube_data_retention_days: int
    closed_account_retention_days: int
    public_signup_enabled: bool


class CloseAccountRequest(BaseModel):
    password: str
    confirm: bool


@router.get("/notices", response_model=NoticesResponse)
async def get_public_notices() -> NoticesResponse:
    """Return support contact and published data retention schedule."""
    settings = get_settings()
    return NoticesResponse(
        support_contact=settings.support_contact.strip(),
        retry_detail_retention_days=settings.retry_detail_retention_days,
        youtube_data_retention_days=settings.youtube_data_retention_days,
        closed_account_retention_days=settings.closed_account_retention_days,
        public_signup_enabled=settings.registration_enabled,
    )


@router.post("/close", response_model=StatusResponse)
async def close_authenticated_account(
    payload: CloseAccountRequest,
    response: Response,
    user: Annotated[User, Depends(get_authenticated_user)],
    _: Annotated[None, Depends(require_csrf)],
    db: Session,
) -> StatusResponse:
    """Confirm password, disable sessions/jobs, revoke integrations, and close the account."""
    if not payload.confirm:
        raise HTTPException(422, "Account closure confirmation is required")
    if not verify_password(payload.password, user.password_hash):
        raise HTTPException(403, "Invalid password")

    await close_account(db, user.id)
    settings = get_settings()
    response.delete_cookie(
        key=settings.access_cookie_name,
        path="/",
        httponly=True,
        samesite="lax",
        secure=settings.is_cookie_secure,
    )
    response.delete_cookie(
        key=settings.csrf_cookie_name,
        path="/",
        httponly=False,
        samesite="lax",
        secure=settings.is_cookie_secure,
    )
    return StatusResponse(status="closed")
