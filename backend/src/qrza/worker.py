"""Celery application shared by the worker and beat containers (SAD section 7.1).

Start a worker with ``celery -A qrza.worker worker -Q critical,notifications,files``
and the scheduler with ``celery -A qrza.worker beat``.
"""

import smtplib

from celery import Celery

from qrza.core.config import get_settings
from qrza.core.mail import MAIL_QUEUE, SEND_EMAIL_TASK, EmailMessage, SmtpSender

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


@celery_app.task(
    name=SEND_EMAIL_TASK,
    autoretry_for=(smtplib.SMTPException, OSError),
    max_retries=5,
    retry_backoff=30,
    retry_backoff_max=900,
    retry_jitter=True,
    ignore_result=True,
)
def send_email(to: str, subject: str, body: str) -> None:
    """Send one plain-text mail (queued by the API's mailer). SMTP and network errors
    are retried with backoff, five times at most; a missing SMTP setting is not."""
    SmtpSender.from_settings(settings).send(EmailMessage(to=to, subject=subject, body=body))


# Celery's CLI looks for ``app`` or ``celery`` on the module given with -A.
app = celery_app
