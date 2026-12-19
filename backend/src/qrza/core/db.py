"""Database engine, session factory and the per-transaction tenant context.

Every request and every background job gets its session from ``tenant_session``,
which opens one transaction and writes the caller's identity into it with
``set_config(..., true)`` (SAD section 4.2). The values are transaction-local, so
they vanish at COMMIT or ROLLBACK, before PgBouncer hands the server connection to
another client. Row-level security policies read them through ``app.*`` functions.
"""

from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol
from uuid import UUID, uuid4

from sqlalchemy import MetaData, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from qrza.core.config import Settings
from qrza.core.request_id import current_request_id

# Stable constraint names so Alembic autogenerate produces predictable migrations.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


SCHEMA = "qrza"


class Base(DeclarativeBase):
    metadata = MetaData(schema=SCHEMA, naming_convention=NAMING_CONVENTION)


def create_engine(settings: Settings) -> AsyncEngine:
    return create_async_engine(
        settings.database_url,
        pool_size=settings.database_pool_size,
        max_overflow=settings.database_max_overflow,
        pool_pre_ping=True,
        echo=settings.database_echo,
        # Statement parameters (password hashes, token hashes, emails) never appear
        # in exception messages or logs.
        hide_parameters=True,
        # PgBouncer runs in transaction mode: asyncpg's statement cache is off and
        # every prepared statement gets a unique name, so two clients sharing one
        # server connection can never collide.
        connect_args={
            "statement_cache_size": 0,
            "prepared_statement_name_func": _statement_name,
        },
    )


def _statement_name() -> str:
    return f"__asyncpg_{uuid4()}__"


_COMMIT_HOOKS = "qrza.commit_hooks"

AfterCommit = Callable[[], Awaitable[None]]


class CommitHook(Protocol):
    async def __call__(self, session: AsyncSession, context: "TenantContext") -> AfterCommit | None:
        """Runs last inside a ``tenant_session`` transaction that is about to commit;
        returns what to run once it has committed, if anything. What it returns must
        not raise: the transaction is already committed by then."""


def create_session_factory(
    engine: AsyncEngine, commit_hooks: Sequence[CommitHook] = ()
) -> async_sessionmaker[AsyncSession]:
    """Sessions whose ``tenant_session`` runs ``commit_hooks`` around each commit."""
    return async_sessionmaker(
        engine, expire_on_commit=False, info={_COMMIT_HOOKS: tuple(commit_hooks)}
    )


class AccessMode(StrEnum):
    MEMBER = "member"
    EXTERNAL = "external"


@dataclass(frozen=True)
class TenantContext:
    """Who is acting, and in which workspace. Never built from request bodies."""

    user_id: UUID | None = None
    workspace_id: UUID | None = None
    access_mode: AccessMode = AccessMode.MEMBER
    oversight: bool = False


_SET_CONTEXT = text(
    "SELECT set_config('app.user_id', :user_id, true),"
    " set_config('app.workspace_id', :workspace_id, true),"
    " set_config('app.access_mode', :access_mode, true),"
    " set_config('app.oversight', :oversight, true),"
    " set_config('app.request_id', :request_id, true)"
)


async def apply_tenant_context(session: AsyncSession, context: TenantContext) -> None:
    """Write the context into the current transaction (transaction-local only)."""
    await session.execute(
        _SET_CONTEXT,
        {
            "user_id": str(context.user_id) if context.user_id else "",
            "workspace_id": str(context.workspace_id) if context.workspace_id else "",
            "access_mode": context.access_mode.value,
            "oversight": "on" if context.oversight else "off",
            # Audit events written in this transaction carry it (never trusted for access).
            "request_id": current_request_id() or "",
        },
    )


@asynccontextmanager
async def tenant_session(
    factory: async_sessionmaker[AsyncSession], context: TenantContext
) -> AsyncIterator[AsyncSession]:
    """One transaction with the tenant context set; commit on success, roll back on error.

    Do not call ``session.commit()`` inside the block: it ends the transaction, and the
    tenant context with it, so the rest of the block runs with no identity and RLS
    returns nothing (fails closed).

    The factory's commit hooks run after the block, still inside the transaction,
    and what they return runs once it has committed (never after a rollback).
    """
    after: list[AfterCommit] = []
    async with factory() as session, session.begin():
        await apply_tenant_context(session, context)
        yield session
        hooks: tuple[CommitHook, ...] = session.info.get(_COMMIT_HOOKS, ())
        for hook in hooks:
            then = await hook(session, context)
            if then is not None:
                after.append(then)
    for then in after:
        await then()


class UnsafeDatabaseRoleError(RuntimeError):
    """The application connected as a role that row-level security would not restrict."""


async def assert_role_respects_rls(engine: AsyncEngine) -> str:
    """Refuse to run as a role that is, or can become, a superuser, a BYPASSRLS role or
    the table owner qrza_owner (SAD section 4.3)."""
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT current_user, array_agg(r.rolname ORDER BY r.rolname)"
                    " FILTER (WHERE r.rolsuper OR r.rolbypassrls OR r.rolname = 'qrza_owner')"
                    " FROM pg_roles r WHERE pg_has_role(current_user, r.oid, 'MEMBER')"
                )
            )
        ).one()
    role, unsafe = row
    if unsafe:
        raise UnsafeDatabaseRoleError(
            f"database role {role!r} is or can become {', '.join(unsafe)}, which bypasses"
            " row-level security; connect as qrza_app"
        )
    return str(role)


def sqlstate(error: DBAPIError) -> str | None:
    """The PostgreSQL SQLSTATE of a failed statement, e.g. ``'23514'``, if the driver gave one."""
    code = getattr(error.orig, "sqlstate", None)
    return code if isinstance(code, str) else None


def _postgres_error(error: DBAPIError) -> object | None:
    """The driver's own PostgreSQL error behind ``error`` (asyncpg's, under the adapter)."""
    orig = error.orig
    if orig is None:
        return None
    diag: object | None = getattr(orig, "diag", None)  # psycopg
    if diag is not None:
        return diag
    return orig.__cause__ if orig.__cause__ is not None else orig


def db_message(error: DBAPIError) -> str | None:
    """The primary message of a failed statement (e.g. a trigger's RAISE text), if given."""
    pg = _postgres_error(error)
    message = getattr(pg, "message", None) or getattr(pg, "message_primary", None)
    return message if isinstance(message, str) else None


def db_constraint(error: DBAPIError) -> str | None:
    """The name of the constraint a failed statement violated, if the driver gave one."""
    name = getattr(_postgres_error(error), "constraint_name", None)
    return name if isinstance(name, str) else None
