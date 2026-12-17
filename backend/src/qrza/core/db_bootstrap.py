"""Create the PostgreSQL roles, schemas and extensions QRZA needs (SAD section 4.3).

Run once per environment, and again whenever a password changes, with a superuser
connection: ``python -m qrza.cli bootstrap-db``. Every statement is idempotent.

Roles:
  qrza_owner     NOLOGIN. Owns every table, so FORCE ROW LEVEL SECURITY applies to it.
  qrza_migrator  LOGIN, member of qrza_owner. Alembic runs as it and SET ROLEs to the owner.
  qrza_app       LOGIN, NOBYPASSRLS. The API and the workers.
  qrza_policy    NOLOGIN, BYPASSRLS. Owns the RLS helper functions only.
  qrza_readonly  LOGIN, NOBYPASSRLS. Reporting and the nightly ledger checks.
"""

from dataclasses import dataclass

import asyncpg

from qrza.core.config import Settings

APP_SCHEMA = "qrza"
HELPER_SCHEMA = "app"

_CREATE_ROLES = """
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'qrza_owner') THEN
        CREATE ROLE qrza_owner NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'qrza_policy') THEN
        CREATE ROLE qrza_policy NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE BYPASSRLS;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'qrza_migrator') THEN
        CREATE ROLE qrza_migrator LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'qrza_app') THEN
        CREATE ROLE qrza_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'qrza_readonly') THEN
        CREATE ROLE qrza_readonly LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;
END
$$;
"""

# Attributes are re-asserted on every run, so a role edited by hand is put back.
_ROLE_ATTRIBUTES = (
    "ALTER ROLE qrza_owner NOLOGIN NOSUPERUSER NOBYPASSRLS",
    "ALTER ROLE qrza_policy NOLOGIN NOSUPERUSER BYPASSRLS",
    "ALTER ROLE qrza_migrator LOGIN NOSUPERUSER NOBYPASSRLS",
    "ALTER ROLE qrza_app LOGIN NOSUPERUSER NOBYPASSRLS",
    "ALTER ROLE qrza_readonly LOGIN NOSUPERUSER NOBYPASSRLS",
    # The migrator becomes the owner; the owner may hand helper functions to qrza_policy.
    "GRANT qrza_owner TO qrza_migrator",
    "GRANT qrza_policy TO qrza_owner",
)


@dataclass(frozen=True)
class BootstrapResult:
    database: str
    roles: tuple[str, ...]


def _asyncpg_dsn(url: str) -> str:
    return url.replace("postgresql+asyncpg://", "postgresql://", 1)


async def _set_password(conn: asyncpg.Connection, role: str, password: str) -> None:
    # format(%I, %L) quotes on the server, so a password can never inject SQL.
    statement = await conn.fetchval(
        "SELECT format('ALTER ROLE %I PASSWORD %L', $1::text, $2::text)", role, password
    )
    await conn.execute(statement)


async def bootstrap_database(settings: Settings) -> BootstrapResult:
    if not settings.database_admin_url:
        raise ValueError("QRZA_DATABASE_ADMIN_URL must be set to bootstrap the database")

    conn = await asyncpg.connect(_asyncpg_dsn(settings.database_admin_url))
    try:
        database = await conn.fetchval("SELECT current_database()")
        quoted_db = await conn.fetchval("SELECT quote_ident($1)", database)
        async with conn.transaction():
            await conn.execute(_CREATE_ROLES)
            for statement in _ROLE_ATTRIBUTES:
                await conn.execute(statement)

            await _set_password(conn, "qrza_app", settings.database_app_password.get_secret_value())
            await _set_password(
                conn, "qrza_migrator", settings.database_migrator_password.get_secret_value()
            )
            await _set_password(
                conn, "qrza_readonly", settings.database_readonly_password.get_secret_value()
            )

            await conn.execute(f"REVOKE ALL ON DATABASE {quoted_db} FROM PUBLIC")
            await conn.execute(
                f"GRANT CONNECT ON DATABASE {quoted_db} TO qrza_app, qrza_migrator, qrza_readonly"
            )
            await conn.execute(f"GRANT CREATE ON DATABASE {quoted_db} TO qrza_owner")
            # Nobody but the owner creates objects in public.
            await conn.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")

            # Extensions need a superuser, so they live here rather than in a migration.
            await conn.execute("CREATE EXTENSION IF NOT EXISTS citext WITH SCHEMA public")
            await conn.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public")

            for schema in (APP_SCHEMA, HELPER_SCHEMA):
                await conn.execute(f"CREATE SCHEMA IF NOT EXISTS {schema} AUTHORIZATION qrza_owner")
                await conn.execute(f"ALTER SCHEMA {schema} OWNER TO qrza_owner")
                await conn.execute(f"REVOKE ALL ON SCHEMA {schema} FROM PUBLIC")
                await conn.execute(
                    f"GRANT USAGE ON SCHEMA {schema} TO qrza_app, qrza_policy, qrza_readonly"
                )

            for role in ("qrza_owner", "qrza_migrator", "qrza_app", "qrza_readonly", "qrza_policy"):
                await conn.execute(
                    f"ALTER ROLE {role} IN DATABASE {quoted_db} "
                    f"SET search_path = {APP_SCHEMA}, public"
                )
    finally:
        await conn.close()

    return BootstrapResult(
        database=database,
        roles=("qrza_owner", "qrza_migrator", "qrza_app", "qrza_policy", "qrza_readonly"),
    )
