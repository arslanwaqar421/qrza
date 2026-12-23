"""The request id follows a request into the Celery tasks it queues."""

from types import SimpleNamespace

import structlog

from qrza.core.request_id import (
    TASK_HEADER,
    _request_id,
    bind_task_request_id,
    carry_request_id,
    unbind_task_request_id,
)


def test_a_queued_task_carries_the_request_id() -> None:
    token = _request_id.set("req-12345678")
    try:
        headers: dict[str, object] = {}
        carry_request_id(headers=headers)
        assert headers == {TASK_HEADER: "req-12345678"}
    finally:
        _request_id.reset(token)
    outside: dict[str, object] = {}
    carry_request_id(headers=outside)
    assert outside == {}


def test_the_worker_binds_only_a_well_formed_request_id() -> None:
    task = SimpleNamespace(request=SimpleNamespace(**{TASK_HEADER: "req-12345678"}))
    bind_task_request_id(task=task)
    assert structlog.contextvars.get_contextvars()["request_id"] == "req-12345678"
    unbind_task_request_id()
    assert "request_id" not in structlog.contextvars.get_contextvars()
    bad = SimpleNamespace(request=SimpleNamespace(**{TASK_HEADER: "x\nforged log line"}))
    bind_task_request_id(task=bad)
    assert "request_id" not in structlog.contextvars.get_contextvars()
