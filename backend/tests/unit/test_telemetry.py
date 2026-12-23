"""Error events are cut down to what is safe to send, and reporting is opt-in."""

from typing import Any

import pytest
import structlog

from qrza.core.config import Environment, Settings
from qrza.core.telemetry import configure_errors, scrub


def event() -> dict[str, Any]:
    return {
        "event_id": "e1",
        "level": "error",
        "release": "1.2.3",
        "environment": "production",
        "exception": {
            "values": [
                {
                    "type": "IntegrityError",
                    "module": "sqlalchemy.exc",
                    "value": "Key (email)=(ayesha@example.pk) already exists",
                    "stacktrace": {
                        "frames": [
                            {
                                "filename": "qrza/service.py",
                                "function": "sign_up",
                                "lineno": 10,
                                "in_app": True,
                                "context_line": "await repo.insert(user)",
                                "vars": {"password": "hunter2", "token": "secret"},
                            }
                        ]
                    },
                }
            ]
        },
        "request": {"headers": {"Authorization": "Bearer abc"}, "data": {"iban": "PK36"}},
        "user": {"email": "ayesha@example.pk", "ip_address": "10.0.0.1"},
        "breadcrumbs": {"values": [{"message": "SELECT * FROM users WHERE email = 'a@b'"}]},
        "extra": {"celery-job": {"args": ["ayesha@example.pk"]}},
        "contexts": {"trace": {"trace_id": "t"}},
        "tags": {"request_id": "r-123456789", "url": "/api/v1/x?token=abc"},
        "logentry": {"message": "something about ayesha@example.pk"},
    }


def test_an_error_event_keeps_only_types_frames_and_tags() -> None:
    kept = scrub(event())
    assert set(kept) == {"event_id", "level", "release", "environment", "exception", "tags"}
    [value] = kept["exception"]["values"]
    assert value == {
        "type": "IntegrityError",
        "module": "sqlalchemy.exc",
        "stacktrace": {
            "frames": [
                {
                    "filename": "qrza/service.py",
                    "function": "sign_up",
                    "lineno": 10,
                    "in_app": True,
                    "context_line": "await repo.insert(user)",
                }
            ]
        },
    }
    assert kept["tags"] == {"request_id": "r-123456789"}
    text = repr(kept)
    for secret in ("ayesha", "hunter2", "Bearer", "PK36", "10.0.0.1", "token=abc"):
        assert secret not in text


def test_our_own_alert_keeps_its_message() -> None:
    kept = scrub({"message": "ledger reconciliation: 1 debt_outstanding mismatch(es)"})
    assert kept["message"].startswith("ledger reconciliation")


def test_the_request_id_in_context_is_tagged() -> None:
    structlog.contextvars.bind_contextvars(request_id="req-abcdefgh")
    try:
        assert scrub({"level": "error"})["tags"] == {"request_id": "req-abcdefgh"}
    finally:
        structlog.contextvars.unbind_contextvars("request_id")


def test_reporting_is_off_without_a_dsn(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("QRZA_SENTRY_DSN", raising=False)
    assert configure_errors(Settings(environment=Environment.TEST)) is False
