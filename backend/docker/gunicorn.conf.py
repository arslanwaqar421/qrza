"""Gunicorn settings for the API container. Override with GUNICORN_* style env vars."""

import multiprocessing
import os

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
