"""Error reporting to GlitchTip, Sentry-compatible (SAD 10.1).

Off unless ``QRZA_SENTRY_DSN`` is set. When on, every event is rebuilt from an
allowlist before it leaves (``scrub``): the exception types and stack frames
(file, function, line, source line), the release, environment and the request
ID. Exception messages, local variables, request data, users, breadcrumbs and
extra context are dropped, because any of them can carry personal data or
secrets (an email in a database error, a token in a header, an account number in
a local). No performance traces or profiles are sent. ``alert`` sends one of our
own messages, built from counts and ids only, so a GlitchTip alert can page.
"""

from typing import Any

import sentry_sdk
import structlog

from qrza.core.config import Settings

# Tags kept from an event; anything else the SDK or an integration adds is dropped.
_TAGS = ("request_id", "task", "kind")
_FRAME_KEYS = ("filename", "module", "function", "lineno", "in_app", "context_line")


def _frames(stacktrace: Any) -> dict[str, Any] | None:
    if not isinstance(stacktrace, dict):
        return None
    frames = [
        {k: f[k] for k in _FRAME_KEYS if k in f}
        for f in stacktrace.get("frames", [])
        if isinstance(f, dict)
    ]
    return {"frames": frames}


def scrub(event: dict[str, Any], _hint: object = None) -> dict[str, Any]:
    """The event cut down to what is safe to send (see the module docstring)."""
    kept: dict[str, Any] = {
        k: event[k]
        for k in ("event_id", "timestamp", "platform", "level", "release", "environment", "sdk")
        if k in event
    }
    exception = event.get("exception")
    if isinstance(exception, dict):
        kept["exception"] = {
            "values": [
                {
                    "type": v.get("type"),
                    "module": v.get("module"),
                    "stacktrace": _frames(v.get("stacktrace")),
                }
                for v in exception.get("values", [])
                if isinstance(v, dict)
            ]
        }
    elif "message" in event:
        # Only our own messages (``alert``); an exception event keeps no text.
        kept["message"] = event["message"]
    tags = event.get("tags")
    kept["tags"] = {k: tags[k] for k in _TAGS if isinstance(tags, dict) and k in tags}
    request_id = structlog.contextvars.get_contextvars().get("request_id")
    if request_id:
        kept["tags"]["request_id"] = str(request_id)
    return kept


def configure_errors(settings: Settings) -> bool:
    """Start error reporting when a DSN is set; True if it started."""
    if settings.sentry_dsn is None:
        return False
    sentry_sdk.init(
        dsn=settings.sentry_dsn.get_secret_value(),
        release=settings.release,
        environment=settings.environment.value,
        before_send=scrub,  # type: ignore[arg-type]
        before_breadcrumb=lambda _crumb, _hint: None,
        max_breadcrumbs=0,
        max_request_body_size="never",
        traces_sample_rate=None,
        send_client_reports=False,
        auto_session_tracking=False,
    )
    return True


def report_exception(exc: BaseException) -> None:
    """Send an unhandled exception (a no-op while reporting is off)."""
    sentry_sdk.capture_exception(exc)


def alert(message: str, **tags: str) -> None:
    """Send one of our own messages, which must hold no personal data."""
    with sentry_sdk.new_scope() as scope:
        for key, value in tags.items():
            scope.set_tag(key, value)
        sentry_sdk.capture_message(message, level="error")
