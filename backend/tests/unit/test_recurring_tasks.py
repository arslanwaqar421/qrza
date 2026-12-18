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
    assert task.apply(kwargs=KWARGS).state == "RETRY"
    assert task.apply(kwargs=KWARGS, retries=5).state == "SUCCESS"  # gave up
    (options,) = asked
    assert (options["argsrepr"], options["kwargsrepr"]) == ("()", "{...}")
    assert options["max_retries"] == 5


def test_other_errors_fail_without_a_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken(job: Job) -> None:
        raise IntegrityError("INSERT", {}, ValueError("duplicate"))

    monkeypatch.setattr(worker, "_occurrence", broken)
    task = celery_app.tasks["qrza.create_recurring_occurrence"]
    asked: list[dict[str, Any]] = []
    monkeypatch.setattr(task, "retry", lambda **options: asked.append(options))
    assert task.apply(kwargs=KWARGS).state == "FAILURE"
    assert asked == []
