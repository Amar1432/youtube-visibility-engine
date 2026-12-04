from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI

from app.db import check_db_connection, engine
from app.routes.auth import router as auth_router
from app.schemas import StatusResponse


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Verify database connectivity on startup and dispose pool on shutdown."""
    await check_db_connection()
    try:
        yield
    finally:
        await engine.dispose()


app = FastAPI(
    title="YouTube Visibility Engine API",
    version="0.1.0",
    lifespan=lifespan,
)

api_router = APIRouter(prefix="/api")
api_router.include_router(auth_router)


@api_router.get("/health", response_model=StatusResponse, tags=["health"])
async def health() -> StatusResponse:
    """Check API and database health."""
    await check_db_connection()
    return StatusResponse(status="ok")


app.include_router(api_router)
