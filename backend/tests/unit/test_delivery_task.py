"""The worker's delivery task, with delivery itself faked (no database or network)."""

import uuid
from typing import Any

import pytest
from celery.exceptions import Retry
from structlog.testing import capture_logs

from qrza import worker
from qrza.core.push import PushError, PushTransientError
from qrza.worker import celery_app

NOTE, USER = uuid.uuid4(), uuid.uuid4()
KWARGS = {"notification_id": str(NOTE), "user_id": str(USER)}


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    seen: list[dict[str, Any]] = []

    async def fake(notification_id: uuid.UUID, user_id: uuid.UUID, *, email: bool) -> None:
        seen.append({"note": notification_id, "user": user_id, "email": email})

    monkeypatch.setattr(worker, "_deliver", fake)
    return seen


def test_the_task_has_its_queue_and_bounded_retries() -> None:
    task = celery_app.tasks["qrza.deliver_notification"]
    assert task.max_retries == worker.PUSH_MAX_RETRIES == 5
    assert celery_app.conf.task_routes["qrza.deliver_notification"] == {"queue": "notifications"}


def test_the_first_attempt_mails_and_pushes(calls: list[dict[str, Any]]) -> None:
    result = celery_app.tasks["qrza.deliver_notification"].apply(kwargs=KWARGS)
    assert result.state == "SUCCESS"
    assert calls == [{"note": NOTE, "user": USER, "email": True}]


def test_a_retry_only_pushes(calls: list[dict[str, Any]]) -> None:
    celery_app.tasks["qrza.deliver_notification"].apply(kwargs=KWARGS, retries=2)
    assert calls == [{"note": NOTE, "user": USER, "email": False}]


def test_a_transient_push_failure_is_retried_with_hidden_arguments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def failing(notification_id: uuid.UUID, user_id: uuid.UUID, *, email: bool) -> None:
        raise PushTransientError("HTTP 503")

    monkeypatch.setattr(worker, "_deliver", failing)
    task = celery_app.tasks["qrza.deliver_notification"]
    asked: list[dict[str, Any]] = []

    def retry(**options: Any) -> Retry:
        asked.append(options)
        return Retry(exc=options["exc"], when=options["countdown"])

    monkeypatch.setattr(task, "retry", retry)
    with capture_logs() as logs:
        assert task.apply(kwargs=KWARGS).state == "RETRY"
        assert task.apply(kwargs=KWARGS, retries=5).state == "SUCCESS"  # gave up
    (options,) = asked
    assert (options["argsrepr"], options["kwargsrepr"]) == ("()", "{...}")
    assert options["max_retries"] == 5
    assert 1 <= options["countdown"] <= 30
    assert [entry["event"] for entry in logs] == ["push_send_retrying", "push_send_gave_up"]


def test_a_refusal_fails_without_a_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    async def refused(notification_id: uuid.UUID, user_id: uuid.UUID, *, email: bool) -> None:
        raise PushError("HTTP 400")

    monkeypatch.setattr(worker, "_deliver", refused)
    task = celery_app.tasks["qrza.deliver_notification"]
    asked: list[dict[str, Any]] = []
    monkeypatch.setattr(task, "retry", lambda **options: asked.append(options))
    result = task.apply(kwargs=KWARGS)
    assert result.state == "FAILURE"
    assert isinstance(result.result, PushError)
    assert str(result.result) == "HTTP 400"
    assert asked == []
