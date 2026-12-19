"""The worker's recurring expense tasks, with the database faked."""

import uuid
from typing import Any

import pytest
from celery.exceptions import Retry
from sqlalchemy.exc import IntegrityError, OperationalError

from qrza import worker
from qrza.modules.recurring.public import Job
from qrza.worker import celery_app

JOB = Job(uuid.uuid4(), uuid.uuid4(), uuid.uuid4())
KWARGS = {
    "recurring_id": str(JOB.recurring_id),
    "workspace_id": str(JOB.workspace_id),
    "user_id": str(JOB.user_id),
}
MARK = f"qrza:recurring:queued:{JOB.recurring_id}"


class Marks:
    """Redis as the queued marks use it: SET NX EX and DEL."""

    def __init__(self) -> None:
        self.keys: dict[str, int] = {}

    def set(self, key: str, value: str, *, nx: bool, ex: int) -> bool | None:
        assert (value, nx) == ("1", True)
        if key in self.keys:
            return None
        self.keys[key] = ex
        return True

    def delete(self, key: str) -> int:
        return 1 if self.keys.pop(key, None) is not None else 0


@pytest.fixture(autouse=True)
def marks(monkeypatch: pytest.MonkeyPatch) -> Marks:
    fake = Marks()
    monkeypatch.setattr(worker, "_marks", lambda: fake)
    return fake


def test_beat_runs_the_scan_every_15_minutes_on_the_scheduled_queue() -> None:
    entry = celery_app.conf.beat_schedule["recurring-expenses"]
    assert entry["task"] == "qrza.run_recurring"
    assert entry["schedule"] == 900
    assert entry["options"] == {"queue": "scheduled"}
    for name in ("qrza.run_recurring", "qrza.create_recurring_occurrence"):
        assert celery_app.conf.task_routes[name] == {"queue": "scheduled"}
    assert "scheduled" in worker.QUEUES


def test_the_scan_queues_one_task_per_due_template_with_ids_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def due() -> list[Job]:
        return [JOB]

    sent: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(worker, "_due", due)
    monkeypatch.setattr(celery_app, "send_task", lambda name, **o: sent.append((name, o)))
    assert celery_app.tasks["qrza.run_recurring"].apply().state == "SUCCESS"
    [(name, options)] = sent
    assert name == "qrza.create_recurring_occurrence"
    assert options["kwargs"] == KWARGS
    assert options["queue"] == "scheduled"
    assert (options["argsrepr"], options["kwargsrepr"]) == ("()", "{...}")


def test_the_occurrence_task_acts_for_the_job_it_was_given(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Job] = []

    async def occurrence(job: Job) -> None:
        seen.append(job)

    monkeypatch.setattr(worker, "_occurrence", occurrence)
    task = celery_app.tasks["qrza.create_recurring_occurrence"]
    assert task.max_retries == 5
    assert task.apply(kwargs=KWARGS).state == "SUCCESS"
    assert seen == [JOB]


def test_database_errors_are_retried_with_hidden_arguments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def down(job: Job) -> None:
        raise OperationalError("SELECT 1", {}, ConnectionError("refused"))

    monkeypatch.setattr(worker, "_occurrence", down)
    task = celery_app.tasks["qrza.create_recurring_occurrence"]
    asked: list[dict[str, Any]] = []

    def retry(**options: Any) -> Retry:
        asked.append(options)
        return Retry(exc=options["exc"], when=options["countdown"])

    monkeypatch.setattr(task, "retry", retry)
    gave_up: list[Job] = []

    async def count(job: Job) -> None:
        gave_up.append(job)

    monkeypatch.setattr(worker, "_gave_up", count)
    assert task.apply(kwargs=KWARGS).state == "RETRY"
    assert gave_up == []
    assert task.apply(kwargs=KWARGS, retries=5).state == "SUCCESS"  # gave up
    (options,) = asked
    assert (options["argsrepr"], options["kwargsrepr"]) == ("()", "{...}")
    assert options["max_retries"] == 5
    # Giving up counts one failure, so the template pauses in the end.
    assert gave_up == [JOB]


def test_other_errors_fail_without_a_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken(job: Job) -> None:
        raise IntegrityError("INSERT", {}, ValueError("duplicate"))

    monkeypatch.setattr(worker, "_occurrence", broken)
    task = celery_app.tasks["qrza.create_recurring_occurrence"]
    asked: list[dict[str, Any]] = []
    monkeypatch.setattr(task, "retry", lambda **options: asked.append(options))
    assert task.apply(kwargs=KWARGS).state == "FAILURE"
    assert asked == []


def test_a_due_template_is_queued_once_until_its_task_finishes(
    monkeypatch: pytest.MonkeyPatch, marks: Marks
) -> None:
    async def due() -> list[Job]:
        return [JOB]

    async def occurrence(job: Job) -> None:
        return None

    sent: list[str] = []
    monkeypatch.setattr(worker, "_due", due)
    monkeypatch.setattr(worker, "_occurrence", occurrence)
    monkeypatch.setattr(celery_app, "send_task", lambda name, **o: sent.append(name))
    scan = celery_app.tasks["qrza.run_recurring"]
    assert scan.apply().state == "SUCCESS"
    assert marks.keys == {MARK: 3600}
    # Still queued (the queue is behind): the next scan leaves it alone.
    assert scan.apply().state == "SUCCESS"
    assert len(sent) == 1
    # Its task ran: the next scan may queue it again, if it is still due.
    assert celery_app.tasks["qrza.create_recurring_occurrence"].apply(kwargs=KWARGS).state == (
        "SUCCESS"
    )
    assert marks.keys == {}
    assert scan.apply().state == "SUCCESS"
    assert len(sent) == 2


def test_a_failed_send_leaves_no_mark(monkeypatch: pytest.MonkeyPatch, marks: Marks) -> None:
    async def due() -> list[Job]:
        return [JOB]

    def broken(name: str, **options: Any) -> None:
        raise ConnectionError("broker down")

    monkeypatch.setattr(worker, "_due", due)
    monkeypatch.setattr(celery_app, "send_task", broken)
    assert celery_app.tasks["qrza.run_recurring"].apply().state == "FAILURE"
    assert marks.keys == {}


def test_a_retry_keeps_the_mark_and_the_end_of_the_task_clears_it(
    monkeypatch: pytest.MonkeyPatch, marks: Marks
) -> None:
    async def down(job: Job) -> None:
        raise OperationalError("SELECT 1", {}, ConnectionError("refused"))

    async def broken(job: Job) -> None:
        raise IntegrityError("INSERT", {}, ValueError("duplicate"))

    async def count(job: Job) -> None:
        raise OperationalError("SELECT 1", {}, ConnectionError("still down"))

    task = celery_app.tasks["qrza.create_recurring_occurrence"]
    monkeypatch.setattr(task, "retry", lambda **o: Retry(exc=o["exc"], when=o["countdown"]))
    monkeypatch.setattr(worker, "_gave_up", count)
    monkeypatch.setattr(worker, "_occurrence", down)
    marks.keys[MARK] = 3600
    assert task.apply(kwargs=KWARGS).state == "RETRY"
    assert MARK in marks.keys
    # Gave up; counting the failure failed too (logged): the mark goes all the same.
    assert task.apply(kwargs=KWARGS, retries=5).state == "SUCCESS"
    assert marks.keys == {}
    marks.keys[MARK] = 3600
    monkeypatch.setattr(worker, "_occurrence", broken)
    assert task.apply(kwargs=KWARGS).state == "FAILURE"
    assert marks.keys == {}
