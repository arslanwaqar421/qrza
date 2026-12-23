"""The worker's delivery task, with delivery itself faked (no database or network)."""

import uuid
from typing import Any

import pytest
from celery.exceptions import Retry
from structlog.testing import capture_logs

from qrza import worker
from qrza.core.outbox import OutboxEvent
from qrza.core.push import PushError, PushTransientError
from qrza.modules.notifications.public import CeleryDeliveryQueue
from qrza.worker import celery_app

NOTE, USER = uuid.uuid4(), uuid.uuid4()
KWARGS = {"notification_id": str(NOTE), "user_id": str(USER)}


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    seen: list[dict[str, Any]] = []

    async def fake(
        notification_id: uuid.UUID, user_id: uuid.UUID, event_id: int | None, *, email: bool
    ) -> None:
        seen.append({"note": notification_id, "user": user_id, "email": email})
        if event_id is not None:
            seen[-1]["event"] = event_id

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


def test_the_outbox_event_reaches_the_delivery(calls: list[dict[str, Any]]) -> None:
    celery_app.tasks["qrza.deliver_notification"].apply(kwargs={**KWARGS, "event_id": 7})
    assert calls == [{"note": NOTE, "user": USER, "email": True, "event": 7}]


def test_a_retry_only_pushes(calls: list[dict[str, Any]]) -> None:
    celery_app.tasks["qrza.deliver_notification"].apply(kwargs=KWARGS, retries=2)
    assert calls == [{"note": NOTE, "user": USER, "email": False}]


def test_a_transient_push_failure_is_retried_with_hidden_arguments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def failing(
        notification_id: uuid.UUID, user_id: uuid.UUID, event_id: int | None, *, email: bool
    ) -> None:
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
    async def refused(
        notification_id: uuid.UUID, user_id: uuid.UUID, event_id: int | None, *, email: bool
    ) -> None:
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


def test_beat_runs_the_outbox_relay_every_few_seconds() -> None:
    entry = celery_app.conf.beat_schedule["outbox-relay"]
    assert entry["task"] == "qrza.relay_outbox"
    assert entry["schedule"] == 5
    assert celery_app.conf.task_routes["qrza.relay_outbox"] == {"queue": "critical"}


async def test_the_relay_queues_one_delivery_per_event_with_ids_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        celery_app, "send_task", lambda name, **options: sent.append((name, options))
    )
    event = OutboxEvent(42, USER, uuid.uuid4(), "notification.created", NOTE)
    await worker._publish(event)
    [(name, options)] = sent
    assert name == "qrza.deliver_notification"
    assert options["queue"] == "notifications"
    assert options["kwargs"] == {"notification_id": str(NOTE), "user_id": str(USER), "event_id": 42}
    assert options["kwargsrepr"] == "{...}"


async def test_the_commit_hook_only_nudges_the_relay() -> None:
    sent: list[tuple[str, dict[str, Any]]] = []

    class Producer:
        def send_task(self, name: str, **options: Any) -> None:
            sent.append((name, options))

    await CeleryDeliveryQueue(Producer()).enqueue([(NOTE, USER)])  # type: ignore[arg-type]
    assert sent == [("qrza.relay_outbox", {"queue": "critical"})]
