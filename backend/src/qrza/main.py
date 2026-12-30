"""FastAPI application factory.

Run locally with ``uvicorn qrza.main:app --reload``; in containers gunicorn
loads the same ``app`` with uvicorn workers.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from redis import Redis as SyncRedis
from redis.asyncio import Redis

from qrza.core.body_limit import BodySizeLimitMiddleware
from qrza.core.client_version import UPDATE_HEADER, ClientVersionMiddleware
from qrza.core.config import Environment, Settings, get_settings
from qrza.core.db import assert_role_respects_rls, create_engine, create_session_factory
from qrza.core.errors import UnhandledErrorMiddleware, register_error_handlers
from qrza.core.ip_location import IpCities
from qrza.core.logging import configure_logging, get_logger
from qrza.core.mail import AppLinks, CeleryMailer, DisabledMailer, Mailer, celery_producer
from qrza.core.metrics import MetricsMiddleware, track_pool
from qrza.core.rate_limit import RateLimitHeadersMiddleware
from qrza.core.request_id import RequestIdMiddleware
from qrza.core.signing_keys import SigningKeys, generate_signing_keys, load_configured_keys
from qrza.core.storage import S3ObjectStorage
from qrza.core.telemetry import configure_errors
from qrza.health.api import router as health_router
from qrza.modules.attachments.public import CeleryCheckQueue
from qrza.modules.attachments.public import router as attachments_router
from qrza.modules.audit.public import AccessDeniedMiddleware
from qrza.modules.audit.public import router as audit_router
from qrza.modules.auth.public import PasswordWork, google_sign_in
from qrza.modules.auth.public import router as auth_router
from qrza.modules.comments.public import router as comments_router
from qrza.modules.debts.http import router as debts_router
from qrza.modules.expenses.public import router as expenses_router
from qrza.modules.groups.public import router as groups_router
from qrza.modules.membership.public import router as membership_router
from qrza.modules.notifications.public import CeleryDeliveryQueue, DeliveryHook
from qrza.modules.notifications.public import router as notifications_router
from qrza.modules.payment_accounts.public import PaymentCipher
from qrza.modules.payment_accounts.public import router as payment_accounts_router
from qrza.modules.recurring.public import router as recurring_router
from qrza.modules.reporting.public import CeleryExportQueue, dashboard_router, home_router
from qrza.modules.reporting.public import exports_router as report_exports_router
from qrza.modules.reporting.public import router as reporting_router
from qrza.modules.settlements.public import router as settlements_router
from qrza.modules.tenancy.public import router as tenancy_router
from qrza.modules.users.public import router as users_router

API_PREFIX = "/api/v1"


def signing_keys(settings: Settings) -> SigningKeys:
    """The configured ES256 pair; local and test runs without one get an ephemeral pair.

    ``Settings`` has already refused missing or invalid keys in staging and production.
    """
    private = settings.jwt_private_key.get_secret_value() if settings.jwt_private_key else None
    keys = load_configured_keys(
        private,
        settings.jwt_public_key,
        settings.jwt_previous_public_key,
        settings.jwt_previous_public_key_expires_at,
    )
    if keys is not None:
        return keys
    if settings.environment not in (Environment.LOCAL, Environment.TEST):  # pragma: no cover
        raise RuntimeError("signing keys are required outside local and test")
    return generate_signing_keys()


def create_app(settings: Settings | None = None) -> FastAPI:  # noqa: PLR0915 - wires every module
    settings = settings or get_settings()
    configure_logging(settings)
    configure_errors(settings)
    log = get_logger("qrza")
    keys = signing_keys(settings)
    if keys.ephemeral and settings.environment is Environment.LOCAL:
        log.warning(
            "jwt_ephemeral_keys",
            hint="set QRZA_JWT_PRIVATE_KEY and QRZA_JWT_PUBLIC_KEY to keep tokens across restarts",
        )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(settings)
        track_pool(engine)
        if settings.database_startup_check:
            role = await assert_role_respects_rls(engine)
            log.info("database_role_checked", role=role)
        redis = Redis.from_url(settings.redis_url)
        # Mail, push, upload checks and exports go through the worker. With no SMTP host
        # (local and test only, Settings refuses that when deployed) no mail is
        # queued; with push off too, notifications stay in the inbox.
        producer = celery_producer(settings)
        mailer: Mailer = CeleryMailer(producer) if settings.smtp_host else DisabledMailer()
        if settings.smtp_host is None:
            log.warning("email_disabled", hint="set QRZA_SMTP_HOST and QRZA_SMTP_FROM")
        # The nudge runs in a worker thread, so its debounce mark uses a sync client.
        nudge_marks = SyncRedis.from_url(settings.redis_url)
        delivery = (
            DeliveryHook(CeleryDeliveryQueue(producer, nudge_marks))
            if settings.smtp_host or settings.push_on
            else None
        )
        app.state.db_engine = engine
        app.state.session_factory = create_session_factory(engine, [delivery] if delivery else [])
        app.state.notification_delivery = delivery
        app.state.redis = redis
        # Made here, inside the loop that will use it.
        app.state.password_work = PasswordWork(
            settings.password_hash_concurrency, settings.password_hash_wait_seconds
        )
        app.state.mailer = mailer
        app.state.google = google_sign_in(settings)
        app.state.file_storage = S3ObjectStorage.from_settings(settings)
        app.state.upload_checks = CeleryCheckQueue(producer)
        app.state.export_builds = CeleryExportQueue(producer)
        log.info("startup", environment=settings.environment.value)
        try:
            yield
        finally:
            producer.close()
            nudge_marks.close()
            await redis.aclose()
            await engine.dispose()
            log.info("shutdown")

    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        lifespan=lifespan,
        # API docs only where nothing is deployed (local and test).
        openapi_url=None if settings.is_deployed else "/openapi.json",
        docs_url=None if settings.is_deployed else "/docs",
        redoc_url=None,
    )

    # Innermost, so the router's route template is on the scope it reads once a
    # refusal has been answered; inside RequestIdMiddleware, so the event has the id.
    app.add_middleware(AccessDeniedMiddleware, path_prefix=API_PREFIX)
    # Next, so it runs before any route reads or parses a body, and its 413
    # still carries the CORS headers and the request id.
    app.add_middleware(BodySizeLimitMiddleware, max_body_bytes=settings.max_request_body_bytes)
    # Bearer tokens only, no cookies, so browsers never send credentials cross-site.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[
            "X-Request-ID",
            "ETag",
            UPDATE_HEADER,
            "RateLimit-Limit",
            "RateLimit-Remaining",
            "RateLimit-Reset",
            "Retry-After",
        ],
    )
    # Inside RequestIdMiddleware, so a 500 carries the request id.
    app.add_middleware(UnhandledErrorMiddleware)
    # Outside UnhandledErrorMiddleware, so the client is on its log line too.
    app.add_middleware(ClientVersionMiddleware, minimum_versions=settings.client_minimum_versions)
    # Outside UnhandledErrorMiddleware, so a 500 after a counted hit has them too.
    app.add_middleware(RateLimitHeadersMiddleware)
    app.add_middleware(RequestIdMiddleware)
    # Outermost, so every answer is counted, a 413 or a 500 included.
    app.add_middleware(MetricsMiddleware)
    register_error_handlers(app)
    app.state.signing_keys = keys
    app.state.payment_cipher = PaymentCipher(
        settings.payment_account_key_ring,
        settings.payment_account_current_key_id,
        settings.payment_account_index_key_bytes,
    )
    app.state.ip_cities = IpCities(settings.ip_city_db)
    app.state.app_links = AppLinks(settings.app_base_url)

    app.include_router(health_router)
    # Domain module routers are mounted under /api/v1 as they are built.
    api_v1 = APIRouter(prefix=API_PREFIX)
    for module_router in (
        auth_router,
        users_router,
        notifications_router,
        tenancy_router,
        membership_router,
        groups_router,
        expenses_router,
        settlements_router,
        debts_router,
        attachments_router,
        comments_router,
        recurring_router,
        reporting_router,
        report_exports_router,
        dashboard_router,
        home_router,
        audit_router,
        payment_accounts_router,
    ):
        api_v1.include_router(module_router)
    app.include_router(api_v1)

    return app


app = create_app()
