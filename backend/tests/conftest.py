import os
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from qrza.core.config import Environment, Settings
from qrza.main import create_app


@pytest.fixture
def settings() -> Settings:
    return Settings(environment=Environment.TEST, _env_file=None)  # type: ignore[call-arg]


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as test_client:
        yield test_client


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if os.environ.get("QRZA_RUN_INTEGRATION") == "1":
        return
    skip = pytest.mark.skip(reason="set QRZA_RUN_INTEGRATION=1 with PostgreSQL and Redis running")
    for item in items:
        if "integration" in item.keywords:
            item.add_marker(skip)
