"""List, create, read, rename, archive and restore groups.

Rules are checked here first so callers get a clear answer; the database
enforces the same ones (policies and guard triggers) and its known refusals come
back as ``GroupsError`` subclasses. Any other database failure is re-raised
unchanged. Every call runs in the request's ``WorkspaceScope``.
"""

import uuid

from qrza.core.ids import uuid7
from qrza.core.logging import get_logger
from qrza.core.paging import cursor_page, read_cursor
from qrza.modules.audit.public import AuditEvent, group_activity
from qrza.modules.groups.domain.errors import GroupForbiddenError, GroupNotFoundError
from qrza.modules.groups.domain.model import (
    CONTRIBUTOR_ROLES,
    Group,
    GroupChanges,
    NewGroup,
    Page,
)
from qrza.modules.groups.repo import groups as repo
from qrza.modules.groups.service.access import (
    managed,
    reading,
    require_manager,
    to_group,
    visible,
    workspace_writable,
)
from qrza.modules.groups.service.errors import translated
from qrza.modules.tenancy.public import WorkspaceScope

log = get_logger(__name__)


async def list_groups(
    scope: WorkspaceScope, page: Page, *, oversight: bool = False
) -> tuple[list[Group], str | None]:
    """Groups the caller takes part in (every group of the workspace under
    oversight), newest first, and the next page's cursor if there is one."""
    after = read_cursor(page.cursor, repo.LIST_KEY)
    async with reading(scope, oversight):
        rows = await repo.list_visible(scope.session, page.limit + 1, after)
    found, following = cursor_page(rows, page.limit, repo.list_key)
    return [to_group(r) for r in found], following


async def get_group(
    scope: WorkspaceScope, group_id: uuid.UUID, *, oversight: bool = False
) -> Group:
    async with reading(scope, oversight, group_id=group_id):
        return await visible(scope, group_id)


async def activity(
    scope: WorkspaceScope,
    group_id: uuid.UUID,
    limit: int,
    cursor: str | None = None,
    *,
    oversight: bool = False,
) -> tuple[list[AuditEvent], str | None]:
    """The group's timeline (expenses, edits, settlements, people), newest first,
    and the next page's cursor; 404 unless the caller can see the group."""
    async with reading(scope, oversight, group_id=group_id):
        await visible(scope, group_id)
        return await group_activity(scope, group_id, limit, cursor)


async def create_group(scope: WorkspaceScope, new: NewGroup) -> Group:
    """Owner, Admin or Member; the caller becomes the group's first participant
    and one of its managers."""
    if scope.role not in CONTRIBUTOR_ROLES:
        raise GroupForbiddenError
    await workspace_writable(scope)
    group_id = uuid7()
    with translated():
        await repo.insert(scope.session, group_id, new.name, new.description)
    log.info(
        "group_created",
        workspace_id=str(scope.workspace_id),
        group_id=str(group_id),
        by=str(scope.user_id),
    )
    return await visible(scope, group_id)


async def update_group(scope: WorkspaceScope, group_id: uuid.UUID, changes: GroupChanges) -> Group:
    """A manager renames the group or changes its description."""
    current = await managed(scope, group_id)
    columns = {
        column: value
        for column, value in changes.columns().items()
        if value != getattr(current, column)
    }
    if not columns:
        return current
    with translated():
        updated = await repo.update(scope.session, group_id, columns)
    if not updated:  # pragma: no cover - RLS agrees with the manager check above
        raise GroupNotFoundError
    return await visible(scope, group_id)


async def archive_group(scope: WorkspaceScope, group_id: uuid.UUID) -> Group:
    """A manager archives the group, which becomes read-only; archiving it again
    changes nothing. The database refuses while the group has open debts
    (``open_balances``)."""
    current = await visible(scope, group_id)
    require_manager(scope, current)
    if current.archived:
        return current
    await workspace_writable(scope)
    with translated():
        archived = await repo.archive(scope.session, group_id)
    if not archived:  # pragma: no cover - the group was read above in this transaction
        raise GroupNotFoundError
    log.info(
        "group_archived",
        workspace_id=str(scope.workspace_id),
        group_id=str(group_id),
        by=str(scope.user_id),
    )
    return await visible(scope, group_id)


async def restore_group(scope: WorkspaceScope, group_id: uuid.UUID) -> Group:
    """A manager restores an archived group, which can change again; restoring an
    active group changes nothing."""
    current = await visible(scope, group_id)
    require_manager(scope, current)
    if not current.archived:
        return current
    await workspace_writable(scope)
    with translated():
        restored = await repo.restore(scope.session, group_id)
    if not restored:  # pragma: no cover - the group was read above in this transaction
        raise GroupNotFoundError
    log.info(
        "group_restored",
        workspace_id=str(scope.workspace_id),
        group_id=str(group_id),
        by=str(scope.user_id),
    )
    return await visible(scope, group_id)
