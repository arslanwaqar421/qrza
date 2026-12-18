"""Celery application shared by the worker and beat containers (SAD section 7.1).

Start a worker with
``celery -A qrza.worker worker -Q critical,notifications,files,scheduled``, a
separate one for report exports with ``celery -A qrza.worker worker -Q reports``
(so a slow build never holds up a password-reset mail), and the scheduler with
``celery -A qrza.worker beat``.
"""

import asyncio
import secrets
import smtplib
import uuid
from typing import Any

from celery import Celery, Task
from celery.exceptions import SoftTimeLimitExceeded
from celery.signals import worker_init
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from qrza.core.config import get_settings
from qrza.core.db import (
    UnsafeDatabaseRoleError,
    assert_role_respects_rls,
    create_engine,
    create_session_factory,
    sqlstate,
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
from qrza.modules.notifications.public import (
    DELIVER_TASK,
    DELIVERY_QUEUE,
    CeleryDeliveryQueue,
    DeliveryHook,
    deliver,
)
from qrza.modules.recurring.public import (
    OCCURRENCE_TASK,
    RUN_EVERY_SECONDS,
    RUN_TASK,
    Job,
    due_jobs,
    post_due,
)
from qrza.modules.recurring.public import QUEUE as RECURRING_QUEUE
from qrza.modules.reporting.public import (
    BUILD_FAILED,
    BUILD_TASK,
    BUILD_TIMED_OUT,
    EXPORT_QUEUE,
    STORAGE_UNAVAILABLE,
    ExportJob,
    build_export,
    fail_export,
)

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
        RUN_TASK: {"queue": RECURRING_QUEUE},
        OCCURRENCE_TASK: {"queue": RECURRING_QUEUE},
        BUILD_TASK: {"queue": EXPORT_QUEUE},
    },
    beat_schedule={
        "recurring-expenses": {
            "task": RUN_TASK,
            "schedule": RUN_EVERY_SECONDS,
            "options": {"queue": RECURRING_QUEUE},
        },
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


# Retries of an upload check after object storage failed (same backoff as mail).
CHECK_MAX_RETRIES = 5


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
    are retried with backoff; after the last one the file stays uploaded and
    completing it again queues a new check. Only ids travel, hidden all the same.
    """
    request = CheckRequest(uuid.UUID(file_id), uuid.UUID(user_id), uuid.UUID(workspace_id))
    retries: int = self.request.retries
    try:
        asyncio.run(_check(request))
    except StorageError as error:
        if retries >= CHECK_MAX_RETRIES:
            log.error("upload_check_gave_up", error=str(error), attempts=retries + 1)
            return
        log.warning("upload_check_retrying", error=str(error), attempt=retries + 1)
        hidden: dict[str, Any] = {"argsrepr": "()", "kwargsrepr": "{...}"}
        raise self.retry(
            exc=error,
            countdown=mail_retry_countdown(retries),
            max_retries=CHECK_MAX_RETRIES,
            **hidden,
        ) from None


# Serialization failure and deadlock: the transaction may pass when run again.
_RETRYABLE_STATES = frozenset({"40001", "40P01"})


def transient(error: BaseException) -> bool:
    if isinstance(error, (OperationalError, InterfaceError, OSError)):
        return True
    return isinstance(error, DBAPIError) and sqlstate(error) in _RETRYABLE_STATES


# Retries of an export build after object storage or the database failed in a
# way that may pass (same backoff as mail).
EXPORT_MAX_RETRIES = 5
# Seconds one try of a build may take: past the soft limit the export is failed
# with build_timed_out; the hard limit ends the worker process if even that hangs.
EXPORT_SOFT_TIME_LIMIT = 120
EXPORT_TIME_LIMIT = 150


async def _export(job: ExportJob) -> None:
    engine = create_engine(settings)
    try:
        await build_export(
            create_session_factory(engine), S3ObjectStorage.from_settings(settings), job
        )
    finally:
        await engine.dispose()


async def _export_failed(job: ExportJob, code: str) -> None:
    engine = create_engine(settings)
    try:
        await fail_export(create_session_factory(engine), job, code)
    finally:
        await engine.dispose()


@celery_app.task(
    name=BUILD_TASK,
    bind=True,
    max_retries=EXPORT_MAX_RETRIES,
    ignore_result=True,
    soft_time_limit=EXPORT_SOFT_TIME_LIMIT,
    time_limit=EXPORT_TIME_LIMIT,
)
def build_report_export(
    self: Task[..., None], export_id: str, user_id: str, workspace_id: str
) -> None:
    """Build one report export as its requester (queued by the API once the
    request committed). Storage errors and transient database errors (a lost
    connection, a serialization failure or deadlock) are retried with backoff;
    after the last one, or any other error, the export is marked failed. Only
    ids travel, hidden all the same. A try that runs past
    ``EXPORT_SOFT_TIME_LIMIT`` fails the export with ``build_timed_out``."""
    job = ExportJob(uuid.UUID(export_id), uuid.UUID(user_id), uuid.UUID(workspace_id))
    retries: int = self.request.retries
    try:
        asyncio.run(_export(job))
    except SoftTimeLimitExceeded:
        log.error("export_timed_out", attempts=retries + 1)
        asyncio.run(_export_failed(job, BUILD_TIMED_OUT))
    except Exception as error:
        storage = isinstance(error, StorageError)
        if not (storage or transient(error)):
            asyncio.run(_export_failed(job, BUILD_FAILED))
            raise
        # A database error's text can hold SQL and values: only its type is logged.
        detail = str(error) if storage else type(error).__name__
        if retries >= EXPORT_MAX_RETRIES:
            log.error("export_gave_up", error=detail, attempts=retries + 1)
            asyncio.run(_export_failed(job, STORAGE_UNAVAILABLE if storage else BUILD_FAILED))
            return
        log.warning("export_retrying", error=detail, attempt=retries + 1)
        hidden: dict[str, Any] = {"argsrepr": "()", "kwargsrepr": "{...}"}
        raise self.retry(
            exc=error,
            countdown=mail_retry_countdown(retries),
            max_retries=EXPORT_MAX_RETRIES,
            **hidden,
        ) from None


# Retries of a recurring occurrence after a database or connection error (same
# backoff as mail); a business refusal is counted by ``post_due`` instead.
RECURRING_MAX_RETRIES = 5


def _recurring_sessions(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    # Notifications the occurrences cause (expense_added, recurring_failed) go
    # out as they do from the API.
    on = settings.smtp_host or settings.push_on
    return create_session_factory(
        engine, [DeliveryHook(CeleryDeliveryQueue(celery_app))] if on else []
    )


async def _due() -> list[Job]:
    engine = create_engine(settings)
    try:
        return await due_jobs(create_session_factory(engine))
    finally:
        await engine.dispose()


async def _occurrence(job: Job) -> None:
    engine = create_engine(settings)
    try:
        await post_due(_recurring_sessions(engine), job)
    finally:
        await engine.dispose()


@celery_app.task(name=RUN_TASK, ignore_result=True)
def run_recurring() -> None:
    """Queue one occurrence task per due recurring expense (run by beat). Only ids
    travel, hidden from events all the same."""
    jobs = asyncio.run(_due())
    for job in jobs:
        celery_app.send_task(
            OCCURRENCE_TASK,
            kwargs={
                "recurring_id": str(job.recurring_id),
                "workspace_id": str(job.workspace_id),
                "user_id": str(job.user_id),
            },
            queue=RECURRING_QUEUE,
            argsrepr="()",
            kwargsrepr="{...}",
        )
    log.info("recurring_queued", count=len(jobs))


@celery_app.task(
    name=OCCURRENCE_TASK, bind=True, max_retries=RECURRING_MAX_RETRIES, ignore_result=True
)
def create_recurring_occurrence(
    self: Task[..., None], recurring_id: str, workspace_id: str, user_id: str
) -> None:
    """Post a recurring expense's due occurrences as its creator, in its workspace.
    Database and connection errors are retried with backoff; anything posted
    before one is rolled back, so a retry starts clean."""
    job = Job(uuid.UUID(recurring_id), uuid.UUID(workspace_id), uuid.UUID(user_id))
    retries: int = self.request.retries
    try:
        asyncio.run(_occurrence(job))
    except Exception as error:
        if not transient(error):
            raise
        if retries >= RECURRING_MAX_RETRIES:
            log.error("recurring_gave_up", error=type(error).__name__, attempts=retries + 1)
            return
        log.warning("recurring_retrying", error=type(error).__name__, attempt=retries + 1)
        hidden: dict[str, Any] = {"argsrepr": "()", "kwargsrepr": "{...}"}
        raise self.retry(
            exc=error,
            countdown=mail_retry_countdown(retries),
            max_retries=RECURRING_MAX_RETRIES,
            **hidden,
        ) from None


# Celery's CLI looks for ``app`` or ``celery`` on the module given with -A.
app = celery_app
