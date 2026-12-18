"""Celery application shared by the worker and beat containers (SAD section 7.1).

Start a worker with ``celery -A qrza.worker worker -Q critical,notifications,files``
and the scheduler with ``celery -A qrza.worker beat``.
"""

import asyncio
import secrets
import smtplib
import uuid
from typing import Any

from celery import Celery, Task
from celery.signals import worker_init
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError

from qrza.core.config import get_settings
from qrza.core.db import (
    UnsafeDatabaseRoleError,
    assert_role_respects_rls,
    create_engine,
    create_session_factory,
)
from qrza.core.logging import get_logger
from qrza.core.mail import (
    MAIL_QUEUE,
    SEND_EMAIL_TASK,
    AppLinks,
    CeleryMailer,
    EmailMessage,
    MailDeliveryError,
    SmtpSender,
)
from qrza.core.push import ExpoPushClient, PushTransientError
from qrza.core.storage import S3ObjectStorage, StorageError
from qrza.modules.attachments.public import CHECK_QUEUE, CHECK_TASK, CheckRequest, check_upload
from qrza.modules.notifications.public import DELIVER_TASK, DELIVERY_QUEUE, deliver

QUEUES = ("critical", "notifications", "files", "reports", "scheduled")

settings = get_settings()

celery_app = Celery("qrza", broker=settings.redis_url, backend=settings.redis_url)
celery_app.conf.update(
    task_default_queue="critical",
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    result_expires=3600,
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    broker_connection_retry_on_startup=True,
    task_routes={
        SEND_EMAIL_TASK: {"queue": MAIL_QUEUE},
        DELIVER_TASK: {"queue": DELIVERY_QUEUE},
        CHECK_TASK: {"queue": CHECK_QUEUE},
    },
)


async def _check_database_role() -> str:
    engine = create_engine(settings)
    try:
        return await assert_role_respects_rls(engine)
    finally:
        await engine.dispose()


@worker_init.connect
def refuse_an_unsafe_database_role(**_: Any) -> None:
    """Before the worker starts its pool (any pool, so once for every process it
    forks): refuse to start, as the API does, when the database role could bypass
    row-level security, e.g. a superuser or the migrator's URL set by mistake.

    Celery logs and swallows an exception from a signal handler, so a failed check
    exits instead.
    """
    if not settings.database_startup_check:
        return
    try:
        role = asyncio.run(_check_database_role())
    except UnsafeDatabaseRoleError as error:
        log.critical("worker_database_role_refused", error=str(error))
        raise SystemExit(1) from None
    except Exception as error:  # cannot tell: do not start unchecked
        log.critical("worker_database_role_check_failed", error=type(error).__name__)
        raise SystemExit(1) from None
    log.info("database_role_checked", role=role)


@celery_app.task(name="qrza.ping")
def ping() -> str:
    """Smoke-test task: proves a worker is consuming from the broker."""
    return "pong"


# Retries of a mail: at most this many, waiting twice as long each time (from
# MAIL_RETRY_BASE_SECONDS, capped at MAIL_RETRY_MAX_SECONDS, with jitter).
MAIL_MAX_RETRIES = 5
MAIL_RETRY_BASE_SECONDS = 30
MAIL_RETRY_MAX_SECONDS = 900
MAIL_RETRYABLE = (smtplib.SMTPException, OSError)

log = get_logger(__name__)


def mail_retry_countdown(retries: int) -> int:
    """Seconds before retry number ``retries + 1``: exponential, capped, jittered."""
    ceiling = min(MAIL_RETRY_MAX_SECONDS, MAIL_RETRY_BASE_SECONDS * 2**retries)
    return secrets.randbelow(ceiling) + 1


@celery_app.task(name=SEND_EMAIL_TASK, bind=True, max_retries=MAIL_MAX_RETRIES, ignore_result=True)
def send_email(self: Task[..., None], to: str, subject: str, body: str) -> None:
    """Send one plain-text mail (queued by the API's mailer). SMTP and network errors
    are retried with backoff, five times at most; a missing SMTP setting is not.

    The body holds a single-use link, so it never reaches a log or an event: each
    retry is republished with its arguments hidden (Celery's autoretry would not
    hide them), and errors are logged by their type only, since an SMTP error's
    text can hold the recipient's address.
    """
    try:
        SmtpSender.from_settings(settings).send(EmailMessage(to=to, subject=subject, body=body))
    except MAIL_RETRYABLE as error:
        retries: int = self.request.retries
        if retries >= MAIL_MAX_RETRIES:
            log.error("email_send_failed", error=type(error).__name__, attempts=retries + 1)
            raise MailDeliveryError(type(error).__name__) from None
        log.warning("email_send_retrying", error=type(error).__name__, attempt=retries + 1)
        # Celery passes these on to the republished message (the stubs omit them).
        hidden: dict[str, Any] = {"argsrepr": "()", "kwargsrepr": "{...}"}
        raise self.retry(
            exc=MailDeliveryError(type(error).__name__),
            countdown=mail_retry_countdown(retries),
            max_retries=MAIL_MAX_RETRIES,
            **hidden,
        ) from None


# Retries of a push after a network error, 429 or 5xx (same backoff as mail).
PUSH_MAX_RETRIES = 5


async def _deliver(notification_id: uuid.UUID, user_id: uuid.UUID, *, email: bool) -> None:
    # A new event loop per task, so the engine is made and disposed in it.
    engine = create_engine(settings)
    try:
        await deliver(
            create_session_factory(engine),
            notification_id,
            user_id,
            push=ExpoPushClient.from_settings(settings) if settings.push_on else None,
            mailer=CeleryMailer(celery_app) if settings.smtp_host else None,
            links=AppLinks(settings.app_base_url),
            email=email,
        )
    finally:
        await engine.dispose()


@celery_app.task(name=DELIVER_TASK, bind=True, max_retries=PUSH_MAX_RETRIES, ignore_result=True)
def deliver_notification(self: Task[..., None], notification_id: str, user_id: str) -> None:
    """Push and mail one notification to its recipient, reading it as them (queued
    by the API after the transaction that caused it committed).

    The mail is queued as its own ``qrza.send_email`` task on the first attempt
    only; a retry, after a push failed in a way that may pass, pushes again. The
    arguments are only ids, hidden from events all the same.
    """
    retries: int = self.request.retries
    try:
        asyncio.run(_deliver(uuid.UUID(notification_id), uuid.UUID(user_id), email=retries == 0))
    except PushTransientError as error:
        if retries >= PUSH_MAX_RETRIES:
            log.error("push_send_gave_up", error=str(error), attempts=retries + 1)
            return
        log.warning("push_send_retrying", error=str(error), attempt=retries + 1)
        hidden: dict[str, Any] = {"argsrepr": "()", "kwargsrepr": "{...}"}
        raise self.retry(
            exc=error,
            countdown=mail_retry_countdown(retries),
            max_retries=PUSH_MAX_RETRIES,
            **hidden,
        ) from None


# Retries of an upload check after object storage or the database failed in a
# way that may pass (same backoff as mail).
CHECK_MAX_RETRIES = 5
CHECK_RETRYABLE: tuple[type[BaseException], ...] = (
    StorageError,
    OperationalError,
    InterfaceError,
    OSError,
)


class TransientCheckError(RuntimeError):
    """A database failure of an upload check, by type only, for Celery's retry."""


def _check_retryable(error: BaseException) -> bool:
    """Storage errors, and database errors of the connection or server rather
    than of the statement (a dropped connection, a restart, a pooler hiccup)."""
    if isinstance(error, CHECK_RETRYABLE):
        return True
    return isinstance(error, DBAPIError) and error.connection_invalidated


def _reason(error: BaseException) -> str:
    # A storage error carries only a code; a database error's text can carry SQL.
    return str(error) if isinstance(error, StorageError) else type(error).__name__


async def _check(request: CheckRequest) -> None:
    engine = create_engine(settings)
    try:
        await check_upload(
            create_session_factory(engine), S3ObjectStorage.from_settings(settings), request
        )
    finally:
        await engine.dispose()


@celery_app.task(name=CHECK_TASK, bind=True, max_retries=CHECK_MAX_RETRIES, ignore_result=True)
def check_uploaded_file(
    self: Task[..., None], file_id: str, user_id: str, workspace_id: str
) -> None:
    """Check one uploaded file as its uploader and mark it ready or quarantined
    (queued by the API once the upload's completion committed). Storage errors
    and transient database errors are retried with backoff; after the last one
    the file stays uploaded and completing it again queues a new check. Only
    ids travel, hidden all the same.
    """
    request = CheckRequest(uuid.UUID(file_id), uuid.UUID(user_id), uuid.UUID(workspace_id))
    retries: int = self.request.retries
    try:
        asyncio.run(_check(request))
    except Exception as error:
        if not _check_retryable(error):
            raise
        reason = _reason(error)
        if retries >= CHECK_MAX_RETRIES:
            log.error("upload_check_gave_up", error=reason, attempts=retries + 1)
            return
        log.warning("upload_check_retrying", error=reason, attempt=retries + 1)
        hidden: dict[str, Any] = {"argsrepr": "()", "kwargsrepr": "{...}"}
        raise self.retry(
            exc=error if isinstance(error, StorageError) else TransientCheckError(reason),
            countdown=mail_retry_countdown(retries),
            max_retries=CHECK_MAX_RETRIES,
            **hidden,
        ) from None


# Celery's CLI looks for ``app`` or ``celery`` on the module given with -A.
app = celery_app
