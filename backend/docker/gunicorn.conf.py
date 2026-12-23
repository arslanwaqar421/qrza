"""Gunicorn settings for the API container. Override with GUNICORN_* style env vars."""

import multiprocessing
import os
import tempfile
from typing import Any

from qrza.core.config import get_settings

bind = os.environ.get("GUNICORN_BIND", "0.0.0.0:8000")
workers = int(os.environ.get("GUNICORN_WORKERS", multiprocessing.cpu_count()))
worker_class = "uvicorn.workers.UvicornWorker"
timeout = int(os.environ.get("GUNICORN_TIMEOUT", "30"))
graceful_timeout = 20
keepalive = 5
accesslog = "-"
errorlog = "-"

# Only these proxies' X-Forwarded-For sets the client address that rate limits
# count (QRZA_TRUSTED_PROXY_IPS, validated by Settings). Empty means no proxy is
# trusted and the TCP peer is the client. "*" would let any client pick its own
# address, so it is refused here whatever the environment.
_trusted_proxies = get_settings().trusted_proxy_ips
if "*" in _trusted_proxies:
    raise SystemExit("QRZA_TRUSTED_PROXY_IPS must list proxies; '*' is not allowed")
forwarded_allow_ips = ",".join(_trusted_proxies)

# Prometheus metrics (QRZA_METRICS_PORT, qrza.core.metrics): each worker writes its
# own files to a fresh directory, and the master serves them combined. Set before
# the workers start, which import prometheus_client.
_settings = get_settings()
if _settings.metrics_port is not None:
    _metrics_dir = tempfile.mkdtemp(prefix="qrza-metrics-")
    os.environ["PROMETHEUS_MULTIPROC_DIR"] = _metrics_dir


# The imports below wait until the directory is set: prometheus_client picks its
# multiprocess mode when first imported, and the workers inherit what the master
# imported.
def when_ready(server: object) -> None:
    from qrza.core.metrics import serve_metrics  # noqa: PLC0415 - after the env var

    serve_metrics(_settings)


def child_exit(server: object, worker: Any) -> None:
    if _settings.metrics_port is not None:
        from prometheus_client import multiprocess  # noqa: PLC0415 - after the env var

        multiprocess.mark_process_dead(worker.pid)
