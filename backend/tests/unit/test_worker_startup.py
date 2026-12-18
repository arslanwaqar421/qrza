"""The worker refuses to start on a database role that bypasses row-level security."""

import pytest
from celery.signals import worker_init
from structlog.testing import capture_logs

from qrza import worker
from qrza.core.db import UnsafeDatabaseRoleError


def _check_returning(role: str, calls: list[str]) -> object:
    async def check() -> str:
        calls.append(role)
        return role

    return check


def test_a_safe_role_lets_the_worker_start(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr(worker, "_check_database_role", _check_returning("qrza_app", calls))
    worker_init.send(sender=None)
    assert calls == ["qrza_app"]


@pytest.mark.parametrize(
    "error",
    [UnsafeDatabaseRoleError("database role 'qrza' is or can become qrza"), OSError("refused")],
)
def test_an_unsafe_or_unchecked_role_stops_the_worker(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    async def check() -> str:
        raise error

    monkeypatch.setattr(worker, "_check_database_role", check)
    # Through the signal itself: Celery swallows a handler's ordinary exception.
    with capture_logs() as logs, pytest.raises(SystemExit) as stopped:
        worker_init.send(sender=None)
    assert stopped.value.code == 1
    assert logs[-1]["log_level"] == "critical"


def test_the_check_follows_the_startup_check_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr(worker, "_check_database_role", _check_returning("qrza", calls))
    monkeypatch.setattr(
        worker, "settings", worker.settings.model_copy(update={"database_startup_check": False})
    )
    worker_init.send(sender=None)
    assert calls == []
