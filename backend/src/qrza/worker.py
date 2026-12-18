"""Celery application shared by the worker and beat containers (SAD section 7.1).

Start a worker with ``celery -A qrza.worker worker -Q critical,notifications,files``
and the scheduler with ``celery -A qrza.worker beat``.
"""

import secrets
import smtplib
from typing import Any

from celery import Celery, Task

from qrza.core.config import get_settings
from qrza.core.logging import get_logger
from qrza.core.mail import (
    MAIL_QUEUE,
    SEND_EMAIL_TASK,
    EmailMessage,
    MailDeliveryError,
    SmtpSender,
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
    task_routes={SEND_EMAIL_TASK: {"queue": MAIL_QUEUE}},
)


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


# Celery's CLI looks for ``app`` or ``celery`` on the module given with -A.
app = celery_app
