"""List, add, edit and archive expense categories: the system set plus the workspace's own.

Owners, Admins and Members add workspace categories (never Viewers); only Owners
and Admins edit or archive them, and nobody changes a system category. Archiving
hides a category from pickers; expenses that have it keep it. The database
refuses any change in an archived workspace. Names arrive normalised
(NFKC, runs of space collapsed, trimmed) and must differ, ignoring case, from
every live system and workspace category; the database stores the same form and
enforces the same rule, so look-alikes cannot race past the check here.
"""

import uuid
from dataclasses import asdict

from qrza.core.ids import uuid7
from qrza.core.logging import get_logger
from qrza.core.paging import cursor_page, read_cursor
from qrza.modules.groups.domain.errors import (
    CategoryExistsError,
    CategoryNotFoundError,
    CategoryVersionConflictError,
    GroupForbiddenError,
)
from qrza.modules.groups.domain.model import (
    CONTRIBUTOR_ROLES,
    OVERSIGHT_ROLES,
    Category,
    CategoryChanges,
    NewCategory,
    Page,
)
from qrza.modules.groups.repo import categories as repo
from qrza.modules.groups.service.access import workspace_writable
from qrza.modules.groups.service.errors import translated
from qrza.modules.tenancy.public import WorkspaceScope

log = get_logger(__name__)


def _category(row: repo.CategoryRow) -> Category:
    return Category(**asdict(row))


async def list_categories(scope: WorkspaceScope, page: Page) -> tuple[list[Category], str | None]:
    """A page of the categories, and the next page's cursor. A cursor this list
    did not give out is a 400."""
    after = read_cursor(page.cursor, repo.LIST_KEY)
    rows = await repo.list_active(scope.session, page.limit + 1, after)
    found, following = cursor_page(rows, page.limit, repo.list_key)
    return [_category(r) for r in found], following


async def create_category(scope: WorkspaceScope, new: NewCategory) -> Category:
    if scope.role not in CONTRIBUTOR_ROLES:
        raise GroupForbiddenError
    await workspace_writable(scope)
    # A workspace category may not shadow a system one either.
    if await repo.name_taken(scope.session, new.name):
        raise CategoryExistsError
    category_id = uuid7()
    with translated():
        await repo.insert(scope.session, category_id, new.name, new.icon, new.color)
    created = await repo.get(scope.session, category_id)
    if created is None:  # pragma: no cover - the row was written above in this transaction
        raise CategoryNotFoundError
    log.info(
        "category_created",
        workspace_id=str(scope.workspace_id),
        category_id=str(category_id),
        by=str(scope.user_id),
    )
    return _category(created)


async def _own(scope: WorkspaceScope, category_id: uuid.UUID) -> repo.CategoryRow:
    """The workspace category ``category_id`` for an Owner or Admin to change.

    404 when it is unknown or another workspace's, 403 for a system category."""
    if scope.role not in OVERSIGHT_ROLES:
        raise GroupForbiddenError
    await workspace_writable(scope)
    found = await repo.get(scope.session, category_id)
    if found is None:
        raise CategoryNotFoundError
    if found.system:
        raise GroupForbiddenError
    return found


async def update_category(
    scope: WorkspaceScope, category_id: uuid.UUID, expected_version: int, changes: CategoryChanges
) -> Category:
    found = await _own(scope, category_id)
    if found.status != "active":
        raise CategoryNotFoundError
    if found.version != expected_version:
        raise CategoryVersionConflictError
    if changes.name is not None and await repo.name_taken(
        scope.session, changes.name, except_id=category_id
    ):
        raise CategoryExistsError
    with translated():
        changed = await repo.update(
            scope.session,
            category_id,
            expected_version,
            name=changes.name,
            icon=changes.icon,
            color=changes.color,
        )
    if not changed:  # changed by someone else since the read above
        raise CategoryVersionConflictError
    log.info(
        "category_updated",
        workspace_id=str(scope.workspace_id),
        category_id=str(category_id),
        by=str(scope.user_id),
    )
    return await _reread(scope, category_id)


async def archive_category(scope: WorkspaceScope, category_id: uuid.UUID) -> Category:
    """Hide the category from pickers; archiving one already archived changes nothing."""
    found = await _own(scope, category_id)
    if found.status == "active":
        with translated():
            await repo.archive(scope.session, category_id)
        log.info(
            "category_archived",
            workspace_id=str(scope.workspace_id),
            category_id=str(category_id),
            by=str(scope.user_id),
        )
    return await _reread(scope, category_id)


async def _reread(scope: WorkspaceScope, category_id: uuid.UUID) -> Category:
    row = await repo.get(scope.session, category_id)
    if row is None:  # pragma: no cover - the row was read or written in this transaction
        raise CategoryNotFoundError
    return _category(row)
