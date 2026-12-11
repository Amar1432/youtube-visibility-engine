import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.auth import legacy_owner_migrated
from app.db import async_session_factory, check_db_connection, engine
from app.jobs import reschedule_reply_checker, start_scheduler, stop_scheduler
from app.routes.accounts import router as accounts_router
from app.routes.admin import router as admin_router
from app.routes.analytics import router as analytics_router
from app.routes.auth import router as auth_router
from app.routes.channels import router as channels_router
from app.routes.comments import router as comments_router
from app.routes.google_login import router as google_login_router
from app.routes.inbox import router as inbox_router
from app.routes.oauth import router as oauth_router
from app.routes.settings import router as settings_router
from app.routes.telegram import router as telegram_router
from app.routes.videos import router as videos_router
from app.routes.webhook import router as webhook_router
from app.routes.workspace_telegram import settings_router as telegram_settings_router
from app.routes.workspace_telegram import webhook_router as telegram_pairing_router
from app.schemas import StatusResponse
from app.services.app_settings import get_or_create_app_settings
from app.services.nebius import close_nebius_client


class _OAuthAccessFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        # Uvicorn's access log arguments include the raw path and query string.
        if isinstance(record.args, tuple) and len(record.args) == 5:
            target = record.args[2]
            if isinstance(target, str):
                path = target.partition("?")[0].rstrip("/")
                return path not in {"/api/oauth/youtube/callback", "/api/auth/google/callback"}
        return True


logging.getLogger("uvicorn.access").addFilter(_OAuthAccessFilter())


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Verify database connectivity, start scheduler, and dispose resources on shutdown."""
    await check_db_connection()
    start_scheduler()
    async with async_session_factory() as session:
        if not await legacy_owner_migrated(session):
            app_settings = await get_or_create_app_settings(session)
            await session.commit()
            reschedule_reply_checker(
                app_settings.reply_check_interval_seconds,
                enabled=app_settings.reply_polling_enabled and app_settings.automation_enabled,
            )
    try:
        yield
    finally:
        stop_scheduler()
        await close_nebius_client()
        await engine.dispose()


app = FastAPI(
    title="YouTube Visibility Engine API",
    version="0.1.0",
    lifespan=lifespan,
)


@app.exception_handler(RequestValidationError)
async def handle_request_validation(request: Request, exc: RequestValidationError):
    if request.url.path.startswith(("/api/auth/", "/api/settings/telegram")):
        return JSONResponse(
            status_code=422,
            content={
                "detail": [
                    {"loc": error["loc"], "msg": error["msg"], "type": error["type"]}
                    for error in exc.errors()
                ]
            },
        )
    return await request_validation_exception_handler(request, exc)


api_router = APIRouter(prefix="/api")
api_router.include_router(auth_router)
api_router.include_router(google_login_router)
api_router.include_router(accounts_router)
api_router.include_router(channels_router)
api_router.include_router(videos_router)
api_router.include_router(comments_router)
api_router.include_router(inbox_router)
api_router.include_router(analytics_router)
api_router.include_router(oauth_router)
api_router.include_router(settings_router)
api_router.include_router(telegram_settings_router)
api_router.include_router(admin_router)


@api_router.get("/health", response_model=StatusResponse, tags=["health"])
async def health() -> StatusResponse:
    """Check API and database health."""
    await check_db_connection()
    return StatusResponse(status="ok")


app.include_router(api_router)
app.include_router(webhook_router)
app.include_router(telegram_router)
app.include_router(telegram_pairing_router)
