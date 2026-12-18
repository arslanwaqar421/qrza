import os
import subprocess
import sys
import time
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from qrza.core import rate_limit
from qrza.core.config import Environment, Settings
from qrza.core.db import create_engine, create_session_factory
from qrza.main import create_app

BACKEND = Path(__file__).resolve().parents[1]
INTEGRATION = os.environ.get("QRZA_RUN_INTEGRATION") == "1"


@pytest.fixture
def settings() -> Settings:
    # Unit tests run without a database, so the startup role check is off here.
    return Settings(
        environment=Environment.TEST,
        database_startup_check=False,
        _env_file=None,  # type: ignore[call-arg]
    )


@pytest.fixture
def one_window(monkeypatch: pytest.MonkeyPatch) -> None:
    """Freeze the rate limiter's clock: every hit of the test lands in the same
    window, so a minute boundary in the middle of it cannot reset the counts.

    List it before the fixtures that make requests (usefixtures does), so their
    hits count in that window too.
    """
    frozen = time.time()
    monkeypatch.setattr(rate_limit, "time", SimpleNamespace(time=lambda: frozen))


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as test_client:
        yield test_client


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if INTEGRATION:
        return
    skip = pytest.mark.skip(reason="set QRZA_RUN_INTEGRATION=1 with PostgreSQL and Redis running")
    for item in items:
        if "integration" in item.keywords:
            item.add_marker(skip)


def run_alembic(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture(scope="session")
def migrated_database() -> None:
    """Bootstrap roles and migrate to head once per test session (integration only)."""
    if not INTEGRATION:
        pytest.skip("integration database not enabled")
    result = subprocess.run(
        [sys.executable, "-m", "qrza.cli", "bootstrap-db"],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    upgrade = run_alembic("upgrade", "head")
    assert upgrade.returncode == 0, upgrade.stderr


@pytest.fixture
def db_settings(migrated_database: None) -> Settings:
    return Settings(environment=Environment.TEST)


@pytest.fixture
async def app_engine(db_settings: Settings) -> AsyncIterator[AsyncEngine]:
    """Engine connected as qrza_app, the role the API uses."""
    engine = create_engine(db_settings)
    yield engine
    await engine.dispose()


@pytest.fixture
def app_sessions(app_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return create_session_factory(app_engine)
