"""FastAPI application factory.

Run locally with ``uvicorn qrza.main:app --reload``; in containers gunicorn
loads the same ``app`` with uvicorn workers.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from redis.asyncio import Redis

from qrza.core.config import Settings, get_settings
from qrza.core.db import assert_role_respects_rls, create_engine, create_session_factory
from qrza.core.errors import register_error_handlers
from qrza.core.logging import configure_logging, get_logger
from qrza.core.request_id import RequestIdMiddleware
from qrza.health.api import router as health_router

API_PREFIX = "/api/v1"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings)
    log = get_logger("qrza")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(settings)
        if settings.database_startup_check:
            role = await assert_role_respects_rls(engine)
            log.info("database_role_checked", role=role)
        redis = Redis.from_url(settings.redis_url)
        app.state.db_engine = engine
        app.state.session_factory = create_session_factory(engine)
        app.state.redis = redis
        log.info("startup", environment=settings.environment.value)
        try:
            yield
        finally:
            await redis.aclose()
            await engine.dispose()
            log.info("shutdown")

    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        lifespan=lifespan,
        openapi_url=None if settings.is_production else "/openapi.json",
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID", "ETag"],
    )
    app.add_middleware(RequestIdMiddleware)
    register_error_handlers(app)

    app.include_router(health_router)
    # Domain module routers are mounted under /api/v1 as they are built.
    api_v1 = APIRouter(prefix=API_PREFIX)
    app.include_router(api_v1)

    return app


app = create_app()
