"""Alembic environment.

Migrations connect as qrza_migrator (QRZA_MIGRATOR_DATABASE_URL) and immediately
SET ROLE qrza_owner, so every table, function and the version table is owned by
qrza_owner and FORCE ROW LEVEL SECURITY applies to it (SAD section 4.3). Run
``python -m qrza.cli bootstrap-db`` once before the first migration.
"""

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from qrza.core.config import get_settings
from qrza.core.db import SCHEMA, Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Import every module's repo models here as they are added, so autogenerate sees them.
target_metadata = Base.metadata


OWNER_ROLE = "qrza_owner"


def _database_url() -> str:
    settings = get_settings()
    if not settings.migrator_database_url:
        raise RuntimeError("QRZA_MIGRATOR_DATABASE_URL must be set to run migrations")
    return settings.migrator_database_url


def run_migrations_offline() -> None:
    """Emit SQL to stdout instead of running it (alembic upgrade head --sql)."""
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        version_table_schema=SCHEMA,
        include_schemas=True,
    )
    with context.begin_transaction():
        context.execute(f"SET ROLE {OWNER_ROLE}")
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    # Session-level on purpose: migrations use a direct connection, never PgBouncer.
    connection.exec_driver_sql(f"SET ROLE {OWNER_ROLE}")
    connection.exec_driver_sql(f"SET search_path = {SCHEMA}, public")
    connection.commit()
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        version_table_schema=SCHEMA,
        include_schemas=True,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    engine = create_async_engine(_database_url(), poolclass=pool.NullPool)
    async with engine.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await engine.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
