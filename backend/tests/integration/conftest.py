"""Fixtures for the integration tests."""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from qrza.core.config import Settings
from qrza.core.db import create_engine


@pytest.fixture
async def seed(db_settings: Settings) -> AsyncIterator[AsyncEngine]:
    """Superuser engine for seeding rows the app role has no path to create yet.

    Only setup goes through it; every assertion runs as qrza_app.
    """
    assert db_settings.database_admin_url, "QRZA_DATABASE_ADMIN_URL is needed for this test"
    engine = create_engine(
        db_settings.model_copy(update={"database_url": db_settings.database_admin_url})
    )
    yield engine
    await engine.dispose()
