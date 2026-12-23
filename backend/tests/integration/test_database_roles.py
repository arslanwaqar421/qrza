"""The roles and tenant context that row-level security depends on (SAD 4.2, 4.3)."""

import uuid
from contextlib import nullcontext

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from qrza.core.config import Settings
from qrza.core.db import (
    AccessMode,
    TenantContext,
    UnsafeDatabaseRoleError,
    assert_role_respects_rls,
    create_engine,
    create_session_factory,
    tenant_session,
)

pytestmark = pytest.mark.integration

CONTEXT_SQL = text(
    "SELECT app.current_user_id(), app.current_workspace(), app.access_mode(), app.oversight_on()"
)


async def test_roles_have_the_documented_attributes(app_engine: AsyncEngine) -> None:
    async with app_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT rolname, rolcanlogin, rolsuper, rolbypassrls FROM pg_roles"
                    " WHERE rolname LIKE 'qrza\\_%' ORDER BY rolname"
                )
            )
        ).all()
    assert {row.rolname: (row.rolcanlogin, row.rolsuper, row.rolbypassrls) for row in rows} == {
        "qrza_app": (True, False, False),
        "qrza_janitor": (False, False, True),
        "qrza_migrator": (True, False, False),
        "qrza_owner": (False, False, False),
        "qrza_policy": (False, False, True),
        "qrza_readonly": (True, False, False),
    }


async def test_app_role_passes_the_startup_check(app_engine: AsyncEngine) -> None:
    assert await assert_role_respects_rls(app_engine) == "qrza_app"


async def test_superuser_fails_the_startup_check(db_settings: Settings) -> None:
    assert db_settings.database_admin_url, "QRZA_DATABASE_ADMIN_URL is needed for this test"
    admin = create_engine(
        db_settings.model_copy(update={"database_url": db_settings.database_admin_url})
    )
    try:
        with pytest.raises(UnsafeDatabaseRoleError):
            await assert_role_respects_rls(admin)
    finally:
        await admin.dispose()


async def test_migrator_fails_the_startup_check(db_settings: Settings) -> None:
    assert db_settings.migrator_database_url, "QRZA_MIGRATOR_DATABASE_URL is needed for this test"
    migrator = create_engine(
        db_settings.model_copy(update={"database_url": db_settings.migrator_database_url})
    )
    try:
        with pytest.raises(UnsafeDatabaseRoleError, match="qrza_owner"):
            await assert_role_respects_rls(migrator)
    finally:
        await migrator.dispose()


async def test_public_cannot_execute_helper_functions(app_engine: AsyncEngine) -> None:
    async with app_engine.connect() as conn:
        functions = (
            await conn.execute(
                text(
                    "SELECT p.oid::regprocedure::text AS name,"
                    " has_function_privilege('public', p.oid, 'EXECUTE') AS public_execute"
                    " FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace"
                    " WHERE n.nspname = 'app'"
                )
            )
        ).all()
        default_grants = (
            await conn.execute(
                text(
                    "SELECT d.defaclrole::regrole::text AS role,"
                    " bool_or(a.grantee = 0) AS public_execute"
                    " FROM pg_default_acl d, aclexplode(d.defaclacl) a"
                    " WHERE d.defaclobjtype = 'f' AND d.defaclnamespace = 0"
                    " GROUP BY d.defaclrole"
                )
            )
        ).all()
    assert functions, "migrations should have created app.* functions"
    assert [row.name for row in functions if row.public_execute] == []
    assert {row.role: row.public_execute for row in default_grants} == {
        "qrza_owner": False,
        "qrza_policy": False,
        "qrza_janitor": False,
    }


@pytest.mark.parametrize("role", ["qrza_owner", "qrza_policy", "qrza_janitor"])
async def test_app_role_cannot_become_a_privileged_role(
    app_sessions: async_sessionmaker[AsyncSession], role: str
) -> None:
    async with app_sessions() as session:
        with pytest.raises(DBAPIError, match="permission denied"):
            await session.execute(text(f"SET ROLE {role}"))


async def test_migrations_are_owned_by_the_owner_role(app_engine: AsyncEngine) -> None:
    async with app_engine.connect() as conn:
        owner = await conn.scalar(
            text(
                "SELECT tableowner FROM pg_tables"
                " WHERE schemaname = 'qrza' AND tablename = 'alembic_version'"
            )
        )
    assert owner == "qrza_owner"


async def test_app_role_cannot_create_objects(
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    async with app_sessions() as session:
        with pytest.raises(DBAPIError, match="permission denied"):
            await session.execute(text("CREATE TABLE qrza.sneaky (id int)"))


async def test_app_role_has_no_temp_tables_and_no_schema_to_create_in(
    app_engine: AsyncEngine,
) -> None:
    """Without TEMP or CREATE, qrza_app cannot make a trigger or function of its own,
    so only the migrations' triggers run at a trigger depth above zero (migration
    0017's notifications_insert policy depends on it)."""
    async with app_engine.connect() as conn:
        temp = await conn.scalar(
            text("SELECT has_database_privilege('qrza_app', current_database(), 'TEMP')")
        )
        creatable = await conn.scalars(
            text(
                "SELECT nspname FROM pg_namespace"
                " WHERE has_schema_privilege('qrza_app', oid, 'CREATE')"
            )
        )
        assert temp is False
        assert list(creatable) == []


async def test_no_context_means_null_identity(
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    async with app_sessions() as session:
        row = (await session.execute(CONTEXT_SQL)).one()
    assert tuple(row) == (None, None, "member", False)


async def test_context_is_visible_inside_the_transaction(
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    context = TenantContext(
        user_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        access_mode=AccessMode.EXTERNAL,
        oversight=True,
    )
    async with tenant_session(app_sessions, context) as session:
        row = (await session.execute(CONTEXT_SQL)).one()
    assert tuple(row) == (context.user_id, context.workspace_id, "external", True)


@pytest.mark.parametrize("fail", [False, True], ids=["after-commit", "after-rollback"])
async def test_context_does_not_leak_to_the_next_transaction(
    db_settings: Settings, fail: bool
) -> None:
    # Exactly one connection, so the second transaction reuses the first one's connection.
    engine = create_engine(
        db_settings.model_copy(update={"database_pool_size": 1, "database_max_overflow": 0})
    )
    sessions = create_session_factory(engine)
    context = TenantContext(user_id=uuid.uuid4(), workspace_id=uuid.uuid4())
    pids = []
    try:
        with pytest.raises(RuntimeError) if fail else nullcontext():
            async with tenant_session(sessions, context) as session:
                pids.append(await session.scalar(text("SELECT pg_backend_pid()")))
                await session.execute(CONTEXT_SQL)
                if fail:
                    raise RuntimeError("boom")
        async with sessions() as session:
            pids.append(await session.scalar(text("SELECT pg_backend_pid()")))
            row = (await session.execute(CONTEXT_SQL)).one()
        assert pids[0] == pids[1]
        assert row[0] is None
        assert row[1] is None
    finally:
        await engine.dispose()
