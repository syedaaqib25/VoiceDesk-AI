"""FastAPI application entrypoint for VoiceDesk AI."""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import Settings, get_settings
from app.db import Database
from app.routers.auth import router as auth_router
from app.routers.ops import router as ops_router
from app.routers.teler import router as teler_router
from app.seed import seed_defaults
from app.services.auth import LoginLimiter, auth_required, sync_admin

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application."""
    settings = settings or get_settings()
    database = Database(settings.database_path)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        seed_defaults(database)
        sync_admin(database, settings)
        if settings.is_production() and not settings.teler_webhook_secret.strip():
            logger.warning(
                "ENVIRONMENT=production without TELER_WEBHOOK_SECRET: "
                "webhook and /ws/media auth disabled"
            )
        yield

    app = FastAPI(title=settings.app_name, version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list(),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.settings = settings
    app.state.database = database
    app.state.live_sessions = {}  # call_id -> VoiceSession, owned by this ASGI event loop
    app.state.login_limiter = LoginLimiter()
    app.include_router(auth_router)
    app.include_router(teler_router)
    app.include_router(ops_router)

    @app.get("/health")
    def health() -> dict[str, object]:
        with database.connect() as conn:
            conn.execute("SELECT 1").fetchone()
        return {
            "status": "ok",
            "service": settings.app_name,
            "environment": settings.environment,
            "database": "ok",
            "ready": settings.is_ready(),
            "ops_auth_required": auth_required(database, settings),
        }

    return app


app = create_app()
