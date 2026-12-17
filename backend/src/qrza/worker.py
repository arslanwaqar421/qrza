"""Celery application shared by the worker and beat containers (SAD section 7.1).

Start a worker with ``celery -A qrza.worker worker -Q critical,notifications,files``
and the scheduler with ``celery -A qrza.worker beat``.
"""

from celery import Celery

from qrza.core.config import get_settings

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
)


@celery_app.task(name="qrza.ping")
def ping() -> str:
    """Smoke-test task: proves a worker is consuming from the broker."""
    return "pong"


# Celery's CLI looks for ``app`` or ``celery`` on the module given with -A.
app = celery_app
