"""The payment key commands and the re-encryption task, with the database faked."""

from typing import Any

import pytest
from celery.exceptions import Retry
from sqlalchemy.exc import OperationalError
from structlog.testing import capture_logs

from qrza import cli, worker
from qrza.modules.payment_accounts.public import REENCRYPT_TASK, Reencrypted
from qrza.worker import celery_app


def test_the_task_runs_on_the_scheduled_queue_and_only_when_asked() -> None:
    assert celery_app.conf.task_routes[REENCRYPT_TASK] == {"queue": "scheduled"}
    assert REENCRYPT_TASK in celery_app.tasks
    assert all(e["task"] != REENCRYPT_TASK for e in celery_app.conf.beat_schedule.values())


def test_a_lost_connection_is_retried_and_then_given_up_loudly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def down() -> Reencrypted:
        raise OperationalError("SELECT secret", {}, Exception("gone"))

    alerts: list[str] = []
    monkeypatch.setattr(worker, "_reencrypt", down)
    monkeypatch.setattr(worker, "alert", lambda message, **_: alerts.append(message))
    task = worker.reencrypt_payment_accounts
    waits: list[dict[str, Any]] = []

    def retry(**kwargs: Any) -> Retry:
        waits.append(kwargs)
        return Retry()

    monkeypatch.setattr(task, "retry", retry)
    with pytest.raises(Retry):
        task.run()
    assert waits[0]["countdown"] > 0 and alerts == []

    task.push_request(retries=worker.REENCRYPT_MAX_RETRIES)
    try:
        with capture_logs() as logs:
            task.run()
    finally:
        task.pop_request()
    assert logs[-1]["log_level"] == "error" and "secret" not in str(logs)
    assert len(alerts) == 1


def test_payment_keys_says_what_each_key_is_for(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    usage = {1: 12, 3: 1}

    async def used() -> dict[int, int]:
        return usage

    monkeypatch.setattr(cli, "_key_usage", used)
    monkeypatch.setattr(cli, "_payment_ring", lambda: ({1, 2, 3}, 3))
    assert cli.main(["payment-keys"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "key 1: 12 accounts - old, still needed: run reencrypt-payment-accounts",
        "key 2: 0 accounts - old, no longer used: can be removed",
        "key 3: 1 account - current",
    ]

    usage[7] = 2
    assert cli.main(["payment-keys"]) == 1
    assert capsys.readouterr().out.splitlines()[-1] == (
        "key 7: 2 accounts - MISSING from QRZA_PAYMENT_ACCOUNT_KEYS: put it back"
    )


def test_reencrypt_payment_accounts_queues_the_task(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sent: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(celery_app, "send_task", lambda name, **kw: sent.append((name, kw)))
    assert cli.main(["reencrypt-payment-accounts"]) == 0
    assert [name for name, _ in sent] == [REENCRYPT_TASK]
    assert "payment-keys" in capsys.readouterr().out
