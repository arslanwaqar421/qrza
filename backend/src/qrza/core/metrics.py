"""Prometheus metrics (SAD 10.1), on their own port and off by default.

The API counts requests and their latency per route template (never the raw
path, so ids and query strings never become labels) and the database
connections it holds. Celery queue depth is read from Redis when Prometheus
scrapes. Labels carry no user, workspace or request data.

The API runs as several Gunicorn workers, so metrics use prometheus_client's
multiprocess mode: ``docker/gunicorn.conf.py`` sets ``PROMETHEUS_MULTIPROC_DIR``
before the workers start and serves the combined registry from the master with
``serve_metrics``, bound to ``QRZA_METRICS_BIND`` (localhost unless set).
"""

import time
from collections.abc import Iterable

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, start_http_server
from prometheus_client.core import GaugeMetricFamily
from prometheus_client.multiprocess import MultiProcessCollector
from prometheus_client.registry import Collector
from redis import Redis
from redis.exceptions import RedisError
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from qrza.core.config import Settings

#: The Celery queues; ``qrza.worker`` serves these.
CELERY_QUEUES = ("critical", "notifications", "files", "reports", "scheduled")
UNMATCHED = "unmatched"
#: Methods counted under their own name; any other becomes ``other``, so a
#: client cannot add label values (and series) by inventing methods.
METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})
OTHER_METHOD = "other"

REQUESTS = Counter(
    "qrza_http_requests_total", "HTTP requests answered", ["method", "route", "status"]
)
LATENCY = Histogram(
    "qrza_http_request_duration_seconds",
    "Time to answer an HTTP request",
    ["method", "route"],
    buckets=(0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
)
DB_CONNECTIONS = Gauge(
    "qrza_db_pool_checked_out",
    "Database connections in use",
    multiprocess_mode="livesum",
)


class MetricsMiddleware:
    """Count every HTTP request by method, route template and status."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        status = 500
        started = time.perf_counter()

        async def send_status(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message["status"])
            await send(message)

        try:
            await self.app(scope, receive, send_status)
        finally:
            route = getattr(scope.get("route"), "path", None) or UNMATCHED
            method = str(scope.get("method", ""))
            if method not in METHODS:
                method = OTHER_METHOD
            REQUESTS.labels(method, route, str(status)).inc()
            LATENCY.labels(method, route).observe(time.perf_counter() - started)


class QueueDepthCollector(Collector):
    """Messages waiting in each Celery queue, read from Redis at scrape time."""

    def __init__(self, redis_url: str) -> None:
        self._redis = Redis.from_url(redis_url, socket_timeout=2, socket_connect_timeout=2)

    def collect(self) -> Iterable[GaugeMetricFamily]:
        depth = GaugeMetricFamily(
            "qrza_celery_queue_length", "Messages waiting in a Celery queue", labels=["queue"]
        )
        up = GaugeMetricFamily("qrza_celery_broker_up", "Whether Redis answered the scrape")
        try:
            lengths = [(q, int(self._redis.llen(q))) for q in CELERY_QUEUES]
        except RedisError:
            up.add_metric([], 0)
        else:
            for queue, length in lengths:
                depth.add_metric([queue], length)
            up.add_metric([], 1)
            yield depth
        yield up


def serve_metrics(settings: Settings) -> bool:
    """Serve every worker's metrics and the queue depths; True if serving."""
    if settings.metrics_port is None:
        return False
    registry = CollectorRegistry()
    MultiProcessCollector(registry)  # type: ignore[no-untyped-call]
    registry.register(QueueDepthCollector(settings.redis_url))
    start_http_server(settings.metrics_port, addr=settings.metrics_bind, registry=registry)
    return True


def track_pool(engine: AsyncEngine) -> None:
    """Keep ``qrza_db_pool_checked_out`` up to date for this engine's pool."""
    pool = engine.sync_engine.pool
    event.listen(pool, "checkout", lambda *_: DB_CONNECTIONS.inc())
    event.listen(pool, "checkin", lambda *_: DB_CONNECTIONS.dec())
