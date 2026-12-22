"""The audit log for Owners and Admins, a group's activity for its participants,
and the record of each oversight read."""

import uuid
from dataclasses import asdict

from qrza.core.paging import split_page
from qrza.modules.audit.domain.errors import AuditForbiddenError
from qrza.modules.audit.domain.model import (
    LOG_ROLES,
    OVERSIGHT_READ,
    PAYMENT_ACCOUNT_REVEALED,
    AuditEvent,
    AuditFilter,
)
from qrza.modules.audit.repo import events as repo
from qrza.modules.tenancy.public import WorkspaceScope


def _event(row: repo.EventRow) -> AuditEvent:
    return AuditEvent(**asdict(row))


async def audit_log(
    scope: WorkspaceScope, found: AuditFilter, limit: int, offset: int
) -> tuple[list[AuditEvent], int | None]:
    """Owner or Admin: the workspace-wide events and those of the caller's
    groups, newest first (row-level security keeps other groups out)."""
    if scope.role not in LOG_ROLES:
        raise AuditForbiddenError
    rows = await repo.list_events(scope.session, asdict(found), limit + 1, offset)
    return split_page([_event(r) for r in rows], limit, offset)


async def group_activity(
    scope: WorkspaceScope, group_id: uuid.UUID, limit: int, offset: int
) -> tuple[list[AuditEvent], int | None]:
    """A group's events, newest first. The caller has already checked that the
    group is visible to them; the database shows only what they may read."""
    filters = asdict(AuditFilter(group_id=group_id))
    rows = await repo.list_events(scope.session, filters, limit + 1, offset)
    return split_page([_event(r) for r in rows], limit, offset)


async def recent_group_activity(scope: WorkspaceScope, limit: int) -> list[AuditEvent]:
    """The newest events of the groups the caller can open, across the workspace.
    Oversight is never on here, so an Owner or Admin sees only their own groups."""
    filters = asdict(AuditFilter(open_groups_only=True))
    rows = await repo.list_events(scope.session, filters, limit, 0)
    return [_event(r) for r in rows]


# How a summary names what was read under oversight.
_READ_WHAT = {
    "expense": "an expense",
    "file": "an attachment",
    "debt": "a debt",
    "settlement": "a payment",
}
_READ_PART = {"history": "the history of ", "comments": "the comments on "}


async def record_oversight_read(
    scope: WorkspaceScope,
    group_id: uuid.UUID | None,
    *,
    entity_type: str | None = None,
    entity_id: uuid.UUID | None = None,
    part: str | None = None,
) -> None:
    """One event per read under oversight, in the reading transaction, naming the
    group and, when one thing in it was read, what it was (its type and id; the
    summary also says which part of it, such as its history or comments)."""
    name = await repo.actor_name(scope.session, scope.user_id) or "Someone"
    if group_id is None:
        etype, eid, what = "workspace", scope.workspace_id, "the workspace's groups"
    else:
        name_of = await repo.group_name(scope.session, group_id)
        group = f"the group {name_of}" if name_of else "a group"
        if entity_type is None or entity_id is None:
            etype, eid, what = "group", group_id, group
        else:
            thing = _READ_PART.get(part or "", "") + _READ_WHAT.get(entity_type, "a record")
            etype, eid, what = entity_type, entity_id, f"{thing} in {group}"
    await repo.insert_event(
        scope.session,
        action=OVERSIGHT_READ,
        workspace_id=scope.workspace_id,
        actor_id=scope.user_id,
        group_id=group_id,
        entity_type=etype,
        entity_id=eid,
        summary=f"{name} viewed {what} with oversight",
    )


async def record_payment_account_reveal(
    scope: WorkspaceScope, account_id: uuid.UUID, owner_id: uuid.UUID, last4: str
) -> None:
    """Who viewed whose payment account in full, in the revealing transaction; a
    workspace event (Owners and Admins read it). Only the last four digits."""
    name = await repo.actor_name(scope.session, scope.user_id) or "Someone"
    owner = await repo.actor_name(scope.session, owner_id) or "someone"
    await repo.insert_event(
        scope.session,
        action=PAYMENT_ACCOUNT_REVEALED,
        workspace_id=scope.workspace_id,
        actor_id=scope.user_id,
        group_id=None,
        entity_type="payment_account",
        entity_id=account_id,
        summary=f"{name} viewed {owner}'s payment account ending {last4}",
        after={"owner_user_id": str(owner_id), "last4": last4},
    )
