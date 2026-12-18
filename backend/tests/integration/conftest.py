"""Fixtures for the integration tests."""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from qrza.core.config import Settings
from qrza.core.db import create_engine, create_session_factory


@pytest.fixture
async def seed(db_settings: Settings) -> AsyncIterator[AsyncEngine]:
    """Superuser engine for seeding rows the app role has no path to create yet.

    Only setup goes through it; every assertion runs as qrza_app or qrza_readonly.
    """
    assert db_settings.database_admin_url, "QRZA_DATABASE_ADMIN_URL is needed for this test"
    engine = create_engine(
        db_settings.model_copy(update={"database_url": db_settings.database_admin_url})
    )
    yield engine
    await engine.dispose()


@pytest.fixture
async def readonly_engine(db_settings: Settings) -> AsyncIterator[AsyncEngine]:
    """Engine connected as qrza_readonly, the reporting role, on the app's database.

    It connects to PostgreSQL directly, as reporting does, not through PgBouncer,
    whose pool only admits qrza_app.
    """
    url = make_url(db_settings.migrator_database_url or db_settings.database_url).set(
        username="qrza_readonly",
        password=db_settings.database_readonly_password.get_secret_value(),
    )
    engine = create_engine(
        db_settings.model_copy(update={"database_url": url.render_as_string(hide_password=False)})
    )
    yield engine
    await engine.dispose()


@pytest.fixture
def readonly_sessions(readonly_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return create_session_factory(readonly_engine)
