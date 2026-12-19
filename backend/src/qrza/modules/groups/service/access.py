"""Finding a group the caller may see, read with oversight, or change.

Oversight (an Owner or Admin reading groups they are not in) is never implied:
the caller asks for it, it is honoured only for those roles, only while the
workspace's Owner has it turned on, only around reads, and it is switched off
again before anything else runs in the transaction. Each such read writes an
audit event in the same transaction.
"""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass

from sqlalchemy.exc import DBAPIError

from qrza.core.db import TenantContext, apply_tenant_context
from qrza.modules.audit.public import record_oversight_read
from qrza.modules.groups.domain.errors import (
    GroupArchivedError,
    GroupForbiddenError,
    GroupNotFoundError,
    OversightDisabledError,
    OversightForbiddenError,
    WorkspaceArchivedError,
)
from qrza.modules.groups.domain.model import (
    CONTRIBUTOR_ROLES,
    EXTERNAL_ROLE,
    OVERSIGHT_ROLES,
    Group,
)
from qrza.modules.groups.repo import access as access_repo
from qrza.modules.groups.repo import groups as repo
from qrza.modules.tenancy.public import WorkspaceScope, get_workspace


def to_group(row: repo.GroupRow) -> Group:
    return Group(**asdict(row))


async def _set_oversight(scope: WorkspaceScope, on: bool) -> None:
    context = TenantContext(user_id=scope.user_id, workspace_id=scope.workspace_id, oversight=on)
    await apply_tenant_context(scope.session, context)


@dataclass(slots=True)
class OversightRead:
    """What a read under oversight was about, for its audit event: the group, and
    the one thing in it that was read (an expense, a debt, a file...), which the
    block names once it has found them."""

    group_id: uuid.UUID | None = None
    entity_type: str | None = None
    entity_id: uuid.UUID | None = None
    part: str | None = None  # "history" or "comments" of the entity, else all of it

    def about(
        self,
        group_id: uuid.UUID,
        entity_type: str | None = None,
        entity_id: uuid.UUID | None = None,
        part: str | None = None,
    ) -> None:
        self.group_id = group_id
        self.entity_type = entity_type
        self.entity_id = entity_id
        self.part = part


@asynccontextmanager
async def reading(
    scope: WorkspaceScope, oversight: bool, *, group_id: uuid.UUID | None = None
) -> AsyncIterator[OversightRead]:
    """Run the block's reads with oversight on when asked, for Owners and Admins
    only, while the workspace allows it; the read is audited, naming ``group_id``
    when it is about one group, or what the block names with ``about`` on the
    ``OversightRead`` it gets (the group and the thing read in it).

    Oversight is switched off again when the block ends; after a database error
    the transaction rolls back, which ends it too.
    """
    read = OversightRead(group_id=group_id)
    if not oversight:
        yield read
        return
    if scope.role not in OVERSIGHT_ROLES:
        raise OversightForbiddenError
    if not await access_repo.oversight_allowed(scope.session):
        raise OversightDisabledError
    await _set_oversight(scope, True)
    try:
        yield read
    except DBAPIError:
        raise  # the transaction is aborted and rolls back, oversight with it
    except Exception:
        await _set_oversight(scope, False)
        raise
    # Only a read that went through is recorded (a missing group is a 404 first).
    await record_oversight_read(
        scope,
        read.group_id,
        entity_type=read.entity_type,
        entity_id=read.entity_id,
        part=read.part,
    )
    await _set_oversight(scope, False)


async def visible(scope: WorkspaceScope, group_id: uuid.UUID) -> Group:
    """The group, if the caller can see it; otherwise the same 404 as for none."""
    row = await repo.get(scope.session, group_id)
    if row is None:
        raise GroupNotFoundError
    return to_group(row)


async def workspace_writable(scope: WorkspaceScope) -> None:
    if (await get_workspace(scope)).archived:
        raise WorkspaceArchivedError


async def writable(scope: WorkspaceScope, group: Group) -> None:
    if scope.role == EXTERNAL_ROLE:
        # An external participant reads no workspace row; ask the database.
        if group.archived:
            raise GroupArchivedError
        if not await access_repo.group_is_writable(scope.session, group.id):
            raise WorkspaceArchivedError
        return
    await workspace_writable(scope)
    if group.archived:
        raise GroupArchivedError


def require_manager(scope: WorkspaceScope, group: Group) -> None:
    """The caller manages the group: the database says so (``is_manager``), and
    they may still record expenses. A Viewer never manages a group, a creator
    demoted to Viewer included, as in ``app.is_group_manager``."""
    if not group.is_manager or scope.role not in CONTRIBUTOR_ROLES:
        raise GroupForbiddenError


async def managed(scope: WorkspaceScope, group_id: uuid.UUID) -> Group:
    """A group the caller participates in and manages, and that can still change."""
    group = await visible(scope, group_id)
    require_manager(scope, group)
    await writable(scope, group)
    return group
