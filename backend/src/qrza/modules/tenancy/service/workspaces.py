"""List, create, read, edit, archive and restore workspaces.

The service checks the role matrix first so callers get a clear answer; the
database enforces the same rules (policies and guard triggers) and its known
refusals come back as ``TenancyError`` subclasses. Any other database failure
is re-raised unchanged.
"""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict

from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.db import TenantContext, db_message, sqlstate, tenant_session
from qrza.core.ids import uuid7
from qrza.core.paging import cursor_page, read_cursor
from qrza.modules.tenancy.domain.errors import (
    CurrencyLockedError,
    PersonalWorkspaceError,
    WorkspaceArchivedError,
    WorkspaceForbiddenError,
    WorkspaceNotFoundError,
)
from qrza.modules.tenancy.domain.model import NewWorkspace, Workspace, WorkspaceChanges
from qrza.modules.tenancy.repo import workspaces as repo
from qrza.modules.tenancy.service.context import WorkspaceScope

Sessions = async_sessionmaker[AsyncSession]

_INSUFFICIENT_PRIVILEGE = "42501"
_CHECK_VIOLATION = "23514"


def _workspace(row: repo.WorkspaceRow) -> Workspace:
    return Workspace(**asdict(row))


@contextmanager
def translated() -> Iterator[None]:
    """Turn the database's known refusals into domain errors."""
    try:
        yield
    except DBAPIError as error:
        code, message = sqlstate(error), db_message(error) or ""
        if code == _INSUFFICIENT_PRIVILEGE:
            raise WorkspaceForbiddenError from None
        if code == _CHECK_VIOLATION and "currency is fixed" in message:
            raise CurrencyLockedError from None
        if code == _CHECK_VIOLATION and "archived" in message:
            raise WorkspaceArchivedError from None
        raise


async def list_workspaces(
    sessions: Sessions, user_id: uuid.UUID, limit: int, cursor: str | None = None
) -> tuple[list[Workspace], str | None]:
    """The workspaces the user is an active member of, archived ones too, one page
    of them, and the next page's cursor if there is one. A cursor this list did
    not give out is a 400."""
    after = read_cursor(cursor, repo.LIST_KEY)
    async with tenant_session(sessions, TenantContext(user_id=user_id)) as session:
        rows = await repo.list_mine(session, limit + 1, after)
    page, following = cursor_page(rows, limit, repo.list_key)
    return [_workspace(row) for row in page], following


async def create_workspace(sessions: Sessions, user_id: uuid.UUID, new: NewWorkspace) -> Workspace:
    """A new organization workspace; the caller becomes its Owner."""
    workspace_id = uuid7()
    async with tenant_session(sessions, TenantContext(user_id=user_id)) as session:
        await repo.insert_organization(
            session,
            workspace_id,
            name=new.name,
            description=new.description,
            base_currency=new.base_currency,
            settlement_policy=new.settlement_policy,
        )
        created = await repo.get(session, workspace_id)
    if created is None:  # pragma: no cover - the insert above made the caller its Owner
        raise WorkspaceNotFoundError
    return _workspace(created)


async def get_workspace(scope: WorkspaceScope) -> Workspace:
    row = await repo.get(scope.session, scope.workspace_id)
    if row is None:  # pragma: no cover - the scope exists only for members
        raise WorkspaceNotFoundError
    return _workspace(row)


async def workspace_currency(scope: WorkspaceScope) -> str:
    """The scope's base currency. Unlike ``get_workspace``, it also answers an
    external participant, who reads no workspace row."""
    found = await repo.currency(scope.session)
    if found is None:  # pragma: no cover - the scope exists only for members and guests
        raise WorkspaceNotFoundError
    return found


async def update_workspace(scope: WorkspaceScope, changes: WorkspaceChanges) -> Workspace:
    """Owner or Admin: name, description, settlement policy and (until the first
    expense) the base currency. Only the Owner turns oversight on or off."""
    if not scope.is_manager:
        raise WorkspaceForbiddenError
    current = await get_workspace(scope)
    if current.archived:
        raise WorkspaceArchivedError
    columns = {
        column: value
        for column, value in changes.columns().items()
        if value != getattr(current, column)
    }
    if not columns:
        return current
    if "oversight_enabled" in columns and not scope.is_owner:
        raise WorkspaceForbiddenError
    with translated():
        updated = await repo.update(scope.session, scope.workspace_id, columns)
    if not updated:  # pragma: no cover - RLS agrees with the role read above
        raise WorkspaceForbiddenError
    return await get_workspace(scope)


async def archive_workspace(scope: WorkspaceScope) -> Workspace:
    """Owner only. An organization workspace becomes read-only; archiving it again
    changes nothing."""
    if not scope.is_owner:
        raise WorkspaceForbiddenError
    current = await get_workspace(scope)
    if current.type == "personal":
        raise PersonalWorkspaceError
    if current.archived:
        return current
    with translated():
        await repo.archive(scope.session, scope.workspace_id)
    return await get_workspace(scope)


async def restore_workspace(scope: WorkspaceScope) -> Workspace:
    """Owner only. An archived workspace becomes active again; restoring an active
    one changes nothing. Groups archived on their own stay archived."""
    if not scope.is_owner:
        raise WorkspaceForbiddenError
    current = await get_workspace(scope)
    if not current.archived:
        return current
    with translated():
        await repo.restore(scope.session, scope.workspace_id)
    return await get_workspace(scope)


async def set_workspace_owner(scope: WorkspaceScope, user_id: uuid.UUID) -> bool:
    """Name ``user_id`` as the scope's workspace Owner; False when no row changed.

    Only the membership module's ownership transfer calls this: the database
    refuses it outside the transaction that accepted a transfer to ``user_id``,
    and its refusals reach the caller unchanged.
    """
    return await repo.set_owner(scope.session, scope.workspace_id, user_id)
