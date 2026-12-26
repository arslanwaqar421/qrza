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
from dataclasses import asdict
from functools import cache
from typing import Any

from celery import Celery, Task
from celery.exceptions import SoftTimeLimitExceeded
from celery.schedules import crontab
from celery.signals import worker_init
from redis import Redis
from redis.exceptions import RedisError
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from qrza.core.anonymize import (
    ANONYMIZE_EVERY_SECONDS,
    ANONYMIZE_QUEUE,
    ANONYMIZE_TASK,
    anonymize_accounts,
)
from qrza.core.antivirus import ClamdScanner, ScanUnavailableError
from qrza.core.cleanup import CLEANUP_EVERY_SECONDS, CLEANUP_QUEUE, CLEANUP_TASK, clean_up
from qrza.core.config import get_settings
from qrza.core.db import (
    UnsafeDatabaseRoleError,
    assert_role_respects_rls,
    create_engine,
    create_session_factory,
    sqlstate,
)
from qrza.core.ip_location import (
    IP_CITIES_EVERY_SECONDS,
    IP_CITIES_QUEUE,
    IP_CITIES_TASK,
    IP_CITIES_TIME_LIMIT,
    IpCityUpdateError,
    update_ip_cities,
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
from qrza.core.metrics import CELERY_QUEUES
from qrza.core.outbox import (
    RELAY_EVERY_SECONDS,
    RELAY_QUEUE,
    RELAY_TASK,
    OutboxEvent,
    already_processed,
    mark_processed,
    relay,
)
from qrza.core.push import ExpoPushClient, PushError, PushTransientError
from qrza.core.reconciliation import (
    RECONCILE_HOUR,
    RECONCILE_MINUTE,
    RECONCILE_QUEUE,
    RECONCILE_TASK,
    find_mismatches,
    report,
)
from qrza.core.storage import S3ObjectStorage, StorageError
from qrza.core.telemetry import alert, configure_errors
from qrza.modules.attachments.public import (
    CHECK_QUEUE,
    CHECK_TASK,
    CheckRequest,
    check_upload,
    quarantine_upload,
)
from qrza.modules.notifications.public import (
    DELIVER_TASK,
    DELIVERY_QUEUE,
    CeleryDeliveryQueue,
    DeliveryHook,
    deliver,
)
from qrza.modules.payment_accounts.public import (
    REENCRYPT_QUEUE,
    REENCRYPT_TASK,
    PaymentCipher,
    Reencrypted,
    reencrypt_accounts,
    report_reencryption,
)
from qrza.modules.recurring.public import (
    OCCURRENCE_TASK,
    RUN_EVERY_SECONDS,
    RUN_TASK,
    Job,
    due_jobs,
    post_due,
    record_gave_up,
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

QUEUES = CELERY_QUEUES

settings = get_settings()
configure_errors(settings)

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
        RELAY_TASK: {"queue": RELAY_QUEUE},
        CLEANUP_TASK: {"queue": CLEANUP_QUEUE},
        ANONYMIZE_TASK: {"queue": ANONYMIZE_QUEUE},
        RECONCILE_TASK: {"queue": RECONCILE_QUEUE},
        IP_CITIES_TASK: {"queue": IP_CITIES_QUEUE},
        REENCRYPT_TASK: {"queue": REENCRYPT_QUEUE},
    },
    beat_schedule={
        "outbox-relay": {
            "task": RELAY_TASK,
            "schedule": RELAY_EVERY_SECONDS,
            # Unrun by the next pass, it is dropped: a backlog never piles up.
            "options": {"queue": RELAY_QUEUE, "expires": RELAY_EVERY_SECONDS},
        },
        "recurring-expenses": {
            "task": RUN_TASK,
            "schedule": RUN_EVERY_SECONDS,
            "options": {"queue": RECURRING_QUEUE},
        },
        "clean-up": {
            "task": CLEANUP_TASK,
            "schedule": CLEANUP_EVERY_SECONDS,
            # A pass not started before the next one is due is dropped.
            "options": {"queue": CLEANUP_QUEUE, "expires": CLEANUP_EVERY_SECONDS},
        },
        "anonymize-accounts": {
            "task": ANONYMIZE_TASK,
            "schedule": ANONYMIZE_EVERY_SECONDS,
            "options": {"queue": ANONYMIZE_QUEUE, "expires": ANONYMIZE_EVERY_SECONDS},
        },
        "ip-cities": {
            "task": IP_CITIES_TASK,
            "schedule": IP_CITIES_EVERY_SECONDS,
            "options": {"queue": IP_CITIES_QUEUE, "expires": IP_CITIES_EVERY_SECONDS},
        },
        "ledger-reconciliation": {
            "task": RECONCILE_TASK,
            "schedule": crontab(hour=RECONCILE_HOUR, minute=RECONCILE_MINUTE),
            "options": {"queue": RECONCILE_QUEUE},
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


# What the relay queues for each outbox event type: the task, its queue, and its
# arguments (ids only).
OUTBOX_ROUTES = {"notification.created": (DELIVER_TASK, DELIVERY_QUEUE)}


async def _publish(event: OutboxEvent) -> None:
    task, queue = OUTBOX_ROUTES[event.event_type]
    celery_app.send_task(
        task,
        kwargs={
            "notification_id": str(event.aggregate_id),
            "user_id": str(event.user_id),
            "event_id": event.id,
        },
        queue=queue,
        argsrepr="()",
        kwargsrepr="{...}",
    )


async def _relay() -> int:
    engine = create_engine(settings)
    try:
        return await relay(create_session_factory(engine), _publish)
    finally:
        await engine.dispose()


@celery_app.task(name=RELAY_TASK, ignore_result=True)
def relay_outbox() -> None:
    """Queue the work outbox events hold (nudged after a commit that wrote some,
    and run by Beat every few seconds); a failed publish waits for a later pass."""
    published = asyncio.run(_relay())
    if published:
        log.info("outbox_relayed", published=published)


async def _deliver(
    notification_id: uuid.UUID, user_id: uuid.UUID, event_id: int | None, *, email: bool
) -> None:
    # A new event loop per task, so the engine is made and disposed in it.
    engine = create_engine(settings)
    try:
        sessions = create_session_factory(engine)
        # The first attempt for an outbox event: skip it if an earlier delivery of
        # the same event (the relay published it twice) already did the work.
        # It is only read here and stamped once the work is done, so a worker
        # that dies midway leaves it for the redelivered task. Two deliveries
        # running at once may both send; that is the outbox's at-least-once.
        first = event_id if email else None
        if first is not None and await already_processed(sessions, first, user_id):
            log.info("outbox_event_already_processed", event_id=event_id)
            return
        try:
            await deliver(
                sessions,
                notification_id,
                user_id,
                push=ExpoPushClient.from_settings(settings) if settings.push_on else None,
                mailer=CeleryMailer(celery_app) if settings.smtp_host else None,
                links=AppLinks(settings.app_base_url),
                email=email,
            )
        except PushError:
            # The mail is queued by now; a retry only pushes again.
            if first is not None:
                await mark_processed(sessions, first, user_id)
            raise
        if first is not None:
            await mark_processed(sessions, first, user_id)
    finally:
        await engine.dispose()


@celery_app.task(name=DELIVER_TASK, bind=True, max_retries=PUSH_MAX_RETRIES, ignore_result=True)
def deliver_notification(
    self: Task[..., None], notification_id: str, user_id: str, event_id: int | None = None
) -> None:
    """Push and mail one notification to its recipient, reading it as them (queued
    by the outbox relay for the event the transaction that caused it wrote; tasks
    queued before the outbox carry no ``event_id``).

    The mail is queued as its own ``qrza.send_email`` task on the first attempt
    only; a retry, after a push failed in a way that may pass, pushes again. The
    arguments are only ids, hidden from events all the same.
    """
    retries: int = self.request.retries
    try:
        asyncio.run(
            _deliver(uuid.UUID(notification_id), uuid.UUID(user_id), event_id, email=retries == 0)
        )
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
# Decoding and re-encoding one image takes seconds. A check still running after
# CHECK_SOFT_TIME_LIMIT is given up and the file quarantined, as a refused image
# is (an image that slow to decode is suspect, and retrying would only hold a
# process again); CHECK_TIME_LIMIT leaves that time, then kills the process.
CHECK_SOFT_TIME_LIMIT = 60
CHECK_TIME_LIMIT = 75
CHECK_RETRYABLE: tuple[type[BaseException], ...] = (
    StorageError,
    RedisError,  # the decode mark: no decode without it
    ScanUnavailableError,  # no verdict: never let through unscanned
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


# Set while a check decodes a file's image (see DecodeAttempts); a day outlives
# any redelivery.
DECODE_MARK_SECONDS = 86400
_DECODE_PREFIX = "qrza:file-check:decoding:"


class RedisDecodeAttempts:
    def begin(self, file_id: uuid.UUID) -> bool:
        key = _DECODE_PREFIX + str(file_id)
        return bool(_marks().set(key, "1", nx=True, ex=DECODE_MARK_SECONDS))

    def end(self, file_id: uuid.UUID) -> None:
        _marks().delete(_DECODE_PREFIX + str(file_id))


# A check killed at the hard limit is requeued as the same message, with the
# same ``retries`` (it may have been slow anywhere: copying, scanning,
# decoding). Deliveries of one message are counted per task id and ``retries``,
# and the count is dropped whenever the check ends without its process dying.
# From the third delivery of the same one, the file is quarantined without
# doing any work again. A check queued again, or ``self.retry()``, starts anew.
CHECK_MAX_DELIVERIES = 3
_DELIVERY_PREFIX = "qrza:file-check:delivery:"


def _delivery(delivery: str) -> int:
    """Which delivery of this message (task id and retries) this is, from 1."""
    key = _DELIVERY_PREFIX + delivery
    pipe = _marks().pipeline()
    pipe.incr(key)
    pipe.expire(key, DECODE_MARK_SECONDS)
    count, _ = pipe.execute()
    return int(count)


def _delivered(delivery: str) -> None:
    """The check ended in this process; a lost count only means one more try."""
    try:
        _marks().delete(_DELIVERY_PREFIX + delivery)
    except (RedisError, OSError) as error:
        log.warning("upload_check_count_not_cleared", error=type(error).__name__)


async def _check(request: CheckRequest) -> None:
    engine = create_engine(settings)
    try:
        await check_upload(
            create_session_factory(engine),
            S3ObjectStorage.from_settings(settings),
            request,
            attempts=RedisDecodeAttempts(),
            scanner=ClamdScanner.from_settings(settings),
        )
    finally:
        await engine.dispose()


async def _quarantine(request: CheckRequest) -> None:
    engine = create_engine(settings)
    try:
        await quarantine_upload(
            create_session_factory(engine), S3ObjectStorage.from_settings(settings), request
        )
    finally:
        await engine.dispose()


@celery_app.task(
    name=CHECK_TASK,
    bind=True,
    max_retries=CHECK_MAX_RETRIES,
    soft_time_limit=CHECK_SOFT_TIME_LIMIT,
    time_limit=CHECK_TIME_LIMIT,
    # A hard time limit kills the process mid-check; the message is then
    # requeued, not acked, so the redelivered check finds the decode mark and
    # quarantines the file (and deletes its copy). Failures are still acked.
    acks_on_timeout=False,
    ignore_result=True,
)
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
    delivery = f"{self.request.id}:{retries}"
    try:
        try:
            if _delivery(delivery) >= CHECK_MAX_DELIVERIES:
                log.error("upload_check_kept_dying", file_id=file_id, attempts=retries + 1)
                asyncio.run(_quarantine(request))
                return
            asyncio.run(_check(request))
        except SoftTimeLimitExceeded:
            log.error("upload_check_timed_out", file_id=file_id)
            asyncio.run(_quarantine(request))
            return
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
    finally:
        # Reached unless the process died: only deliveries that died are counted.
        _delivered(delivery)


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
        engine, [DeliveryHook(CeleryDeliveryQueue(celery_app, _marks()))] if on else []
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


async def _gave_up(job: Job) -> None:
    engine = create_engine(settings)
    try:
        await record_gave_up(_recurring_sessions(engine), job)
    finally:
        await engine.dispose()


# A due template is queued once, until its task finishes: beat scans every 15
# minutes, and while the queue is behind, a template still due would otherwise
# be queued again on every scan. The mark expires by itself in case a task is
# lost; a retry keeps it.
QUEUED_MARK_SECONDS = 3600
_QUEUED_PREFIX = "qrza:recurring:queued:"


@cache
def _marks() -> Redis:
    return Redis.from_url(settings.redis_url)


def _mark_queued(recurring_id: uuid.UUID) -> bool:
    """Mark the template queued; False when it already is."""
    key = _QUEUED_PREFIX + str(recurring_id)
    return bool(_marks().set(key, "1", nx=True, ex=QUEUED_MARK_SECONDS))


def _clear_queued(recurring_id: uuid.UUID) -> None:
    """Its task finished: the next scan may queue it again. Best effort: if Redis
    is gone, the mark expires by itself."""
    try:
        _marks().delete(_QUEUED_PREFIX + str(recurring_id))
    except (RedisError, OSError) as error:
        log.warning("recurring_mark_not_cleared", error=type(error).__name__)


@celery_app.task(name=RUN_TASK, ignore_result=True)
def run_recurring() -> None:
    """Queue one occurrence task per due recurring expense (run by beat), unless
    one is queued for it already. Only ids travel, hidden from events all the
    same."""
    jobs = asyncio.run(_due())
    queued = 0
    for job in jobs:
        if not _mark_queued(job.recurring_id):
            continue
        try:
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
        except Exception:
            _clear_queued(job.recurring_id)
            raise
        queued += 1
    log.info("recurring_queued", count=queued, already_queued=len(jobs) - queued)


@celery_app.task(
    name=OCCURRENCE_TASK, bind=True, max_retries=RECURRING_MAX_RETRIES, ignore_result=True
)
def create_recurring_occurrence(
    self: Task[..., None], recurring_id: str, workspace_id: str, user_id: str
) -> None:
    """Post a recurring expense's due occurrences as its creator, in its workspace.
    Database and connection errors are retried with backoff; anything posted
    before one is rolled back, so a retry starts clean. After the last retry one
    failure is counted, so a template that fails every time is paused in the end."""
    job = Job(uuid.UUID(recurring_id), uuid.UUID(workspace_id), uuid.UUID(user_id))
    retries: int = self.request.retries
    try:
        asyncio.run(_occurrence(job))
    except Exception as error:
        if not transient(error):
            _clear_queued(job.recurring_id)
            raise
        if retries >= RECURRING_MAX_RETRIES:
            log.error("recurring_gave_up", error=type(error).__name__, attempts=retries + 1)
            try:
                asyncio.run(_gave_up(job))
            except Exception as failed:  # the database may still be down: log only
                log.error("recurring_failure_not_counted", error=type(failed).__name__)
            _clear_queued(job.recurring_id)
            return
        log.warning("recurring_retrying", error=type(error).__name__, attempt=retries + 1)
        hidden: dict[str, Any] = {"argsrepr": "()", "kwargsrepr": "{...}"}
        raise self.retry(
            exc=error,
            countdown=mail_retry_countdown(retries),
            max_retries=RECURRING_MAX_RETRIES,
            **hidden,
        ) from None
    _clear_queued(job.recurring_id)


async def _clean_up() -> dict[str, int]:
    engine = create_engine(settings)
    try:
        swept = await clean_up(
            create_session_factory(engine), S3ObjectStorage.from_settings(settings)
        )
    finally:
        await engine.dispose()
    return asdict(swept)


@celery_app.task(name=CLEANUP_TASK, ignore_result=True)
def clean_up_old_data() -> None:
    """Remove old notifications, abandoned uploads, expired exports and delivered
    outbox events, and mark expired invitations (run by Beat, hourly)."""
    log.info("cleanup_done", **asyncio.run(_clean_up()))


async def _anonymize_accounts() -> dict[str, int]:
    engine = create_engine(settings)
    try:
        done = await anonymize_accounts(create_session_factory(engine))
    finally:
        await engine.dispose()
    return asdict(done)


@celery_app.task(name=ANONYMIZE_TASK, ignore_result=True)
def anonymize_deleted_accounts() -> None:
    """Erase the personal data of accounts whose deletion was requested 30 days ago
    (run by Beat, hourly)."""
    log.info("anonymize_done", **asyncio.run(_anonymize_accounts()))


async def _reconcile() -> None:
    engine = create_engine(settings)
    try:
        report(await find_mismatches(create_session_factory(engine)))
    finally:
        await engine.dispose()


@celery_app.task(name=RECONCILE_TASK, ignore_result=True)
def reconcile_ledger() -> None:
    """Recompute every debt and revision from the ledger and alert on a mismatch
    (run by Beat, nightly)."""
    asyncio.run(_reconcile())


@celery_app.task(name=IP_CITIES_TASK, ignore_result=True, time_limit=IP_CITIES_TIME_LIMIT)
def update_ip_city_database() -> None:
    """Download the month's IP-to-city database once it is out (run by Beat, hourly).
    A failure keeps the file in use and waits for the next pass."""
    if settings.ip_city_db is None:
        return
    try:
        if update_ip_cities(settings.ip_city_db):
            log.info("ip_city_db_updated")
    except IpCityUpdateError as error:
        log.warning("ip_city_db_update_failed", error=str(error))


# Retries of a re-encryption run after a database or connection error (same backoff
# as mail); each one takes up where the last stopped.
REENCRYPT_MAX_RETRIES = 5


async def _reencrypt() -> Reencrypted:
    engine = create_engine(settings)
    try:
        cipher = PaymentCipher(
            settings.payment_account_key_ring,
            settings.payment_account_current_key_id,
            settings.payment_account_index_key_bytes,
        )
        return await reencrypt_accounts(create_session_factory(engine), cipher)
    finally:
        await engine.dispose()


@celery_app.task(
    name=REENCRYPT_TASK, bind=True, max_retries=REENCRYPT_MAX_RETRIES, ignore_result=True
)
def reencrypt_payment_accounts(self: Task[..., None]) -> None:
    """Move every payment account to the current key after a rotation (queued by hand
    with ``qrza.cli reencrypt-payment-accounts``, never by Beat)."""
    retries: int = self.request.retries
    try:
        done = asyncio.run(_reencrypt())
    except Exception as error:
        if not transient(error):
            raise
        reason = type(error).__name__
        if retries >= REENCRYPT_MAX_RETRIES:
            log.error("payment_accounts_reencryption_gave_up", error=reason, attempts=retries + 1)
            alert("payment account re-encryption gave up: run it again")
            return
        log.warning("payment_accounts_reencryption_retrying", error=reason, attempt=retries + 1)
        raise self.retry(
            exc=error, countdown=mail_retry_countdown(retries), max_retries=REENCRYPT_MAX_RETRIES
        ) from None
    report_reencryption(done)


# Celery's CLI looks for ``app`` or ``celery`` on the module given with -A.
app = celery_app
