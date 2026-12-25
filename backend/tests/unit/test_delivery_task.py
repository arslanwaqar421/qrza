"""The worker's delivery task, with delivery itself faked (no database or network)."""

import uuid
from typing import Any

import pytest
from celery.exceptions import Retry
from redis.exceptions import ConnectionError as RedisConnectionError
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

    marks = Marks()
    queue = CeleryDeliveryQueue(Producer(), marks)  # type: ignore[arg-type]
    await queue.enqueue()
    await queue.enqueue()  # within the quiet second: no second nudge
    assert sent == [("qrza.relay_outbox", {"queue": "critical", "expires": 5})]
    assert marks.set_with == [("qrza:outbox:nudged", True, 1)] * 2

    marks.down = True  # Redis cannot be asked: nudge anyway
    await queue.enqueue()
    assert len(sent) == 2


class Marks:
    """A Redis stand-in for SET NX EX; ``down`` makes it raise."""

    def __init__(self) -> None:
        self.keys: set[str] = set()
        self.set_with: list[tuple[str, bool, int]] = []
        self.down = False

    def set(self, key: str, value: str, *, nx: bool, ex: int) -> bool:
        if self.down:
            raise RedisConnectionError("down")
        self.set_with.append((key, nx, ex))
        if key in self.keys:
            return False
        self.keys.add(key)
        return True


def test_beat_and_nudges_expire_after_one_relay_interval() -> None:
    assert celery_app.conf.beat_schedule["outbox-relay"]["options"] == {
        "queue": "critical",
        "expires": 5,
    }


class Outbox:
    """The outbox's processed stamp, kept in memory."""

    def __init__(self) -> None:
        self.processed: set[int] = set()
        self.delivered = 0
        self.crash: BaseException | None = None

    async def already_processed(self, sessions: Any, event_id: int, user_id: uuid.UUID) -> bool:
        return event_id in self.processed

    async def mark_processed(self, sessions: Any, event_id: int, user_id: uuid.UUID) -> None:
        self.processed.add(event_id)

    async def deliver(self, *args: Any, **options: Any) -> None:
        if self.crash is not None:
            raise self.crash
        self.delivered += 1


class Engine:
    async def dispose(self) -> None:
        pass


@pytest.fixture
def outbox(monkeypatch: pytest.MonkeyPatch) -> Outbox:
    found = Outbox()
    monkeypatch.setattr(worker, "already_processed", found.already_processed)
    monkeypatch.setattr(worker, "mark_processed", found.mark_processed)
    monkeypatch.setattr(worker, "deliver", found.deliver)
    monkeypatch.setattr(worker, "create_engine", lambda settings: Engine())
    monkeypatch.setattr(worker, "create_session_factory", lambda engine: None)
    return found


async def test_a_task_redelivered_after_a_crash_still_delivers(outbox: Outbox) -> None:
    outbox.crash = SystemExit()  # the worker dies midway
    with pytest.raises(SystemExit):
        await worker._deliver(NOTE, USER, 7, email=True)
    assert outbox.processed == set()

    outbox.crash = None  # redelivered (acks_late)
    await worker._deliver(NOTE, USER, 7, email=True)
    assert (outbox.delivered, outbox.processed) == (1, {7})

    # Published twice: the second delivery does nothing.
    await worker._deliver(NOTE, USER, 7, email=True)
    assert outbox.delivered == 1


async def test_the_event_is_stamped_before_a_push_retry(outbox: Outbox) -> None:
    outbox.crash = PushTransientError("HTTP 503")  # the mail is queued by now
    with pytest.raises(PushTransientError):
        await worker._deliver(NOTE, USER, 7, email=True)
    assert outbox.processed == {7}
    # The retry pushes again; it neither checks nor stamps the event.
    outbox.crash = None
    await worker._deliver(NOTE, USER, 7, email=False)
    assert outbox.delivered == 1


def test_beat_runs_the_clean_up_hourly_on_the_scheduled_queue() -> None:
    entry = celery_app.conf.beat_schedule["clean-up"]
    assert entry["task"] == "qrza.clean_up"
    assert entry["schedule"] == 3600
    assert entry["options"] == {"queue": "scheduled", "expires": 3600}
    assert celery_app.conf.task_routes["qrza.clean_up"] == {"queue": "scheduled"}
    assert "qrza.clean_up" in celery_app.tasks


def test_beat_runs_the_anonymising_job_hourly_on_the_scheduled_queue() -> None:
    entry = celery_app.conf.beat_schedule["anonymize-accounts"]
    assert entry["task"] == "qrza.anonymize_accounts"
    assert entry["schedule"] == 3600
    assert entry["options"] == {"queue": "scheduled", "expires": 3600}
    assert celery_app.conf.task_routes["qrza.anonymize_accounts"] == {"queue": "scheduled"}
    assert "qrza.anonymize_accounts" in celery_app.tasks
