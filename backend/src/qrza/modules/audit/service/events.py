"""The audit log for Owners and Admins, a group's activity for its participants,
and the record of each oversight read."""

import uuid
from collections.abc import AsyncIterable
from dataclasses import asdict

from qrza.core.paging import cursor_page, read_cursor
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
    fields = asdict(row)
    del fields["seq"]  # only the cursor needs it
    return AuditEvent(**fields)


async def _page(
    scope: WorkspaceScope, filters: AuditFilter, limit: int, cursor: str | None
) -> tuple[list[AuditEvent], str | None]:
    after = read_cursor(cursor, repo.LIST_KEY)
    rows = await repo.list_events(scope.session, asdict(filters), limit + 1, after)
    page, following = cursor_page(rows, limit, repo.list_key)
    return [_event(r) for r in page], following


async def audit_log(
    scope: WorkspaceScope, found: AuditFilter, limit: int, cursor: str | None = None
) -> tuple[list[AuditEvent], str | None]:
    """Owner or Admin: the workspace-wide events and those of the caller's
    groups, newest first (row-level security keeps other groups out), and the
    next page's cursor. A cursor this list did not give out is a 400."""
    if scope.role not in LOG_ROLES:
        raise AuditForbiddenError
    return await _page(scope, found, limit, cursor)


async def group_activity(
    scope: WorkspaceScope, group_id: uuid.UUID, limit: int, cursor: str | None = None
) -> tuple[list[AuditEvent], str | None]:
    """A group's events, newest first, and the next page's cursor. The caller
    has already checked that the group is visible to them; the database shows
    only what they may read."""
    return await _page(scope, AuditFilter(group_id=group_id), limit, cursor)


async def recent_group_activity(scope: WorkspaceScope, limit: int) -> list[AuditEvent]:
    """The newest events of the groups the caller can open, across the workspace.
    Oversight is never on here, so an Owner or Admin sees only their own groups."""
    filters = asdict(AuditFilter(open_groups_only=True))
    rows = await repo.list_events(scope.session, filters, limit)
    return [_event(r) for r in rows]


async def activity_across(
    scopes: AsyncIterable[WorkspaceScope], limit: int, cursor: str | None = None
) -> tuple[list[AuditEvent], str | None]:
    """The events of the groups the caller can open in every one of ``scopes`` (each
    a workspace, read while its scope is open), newest first, and the next
    page's cursor. A cursor this list did not give out is a 400."""
    after = read_cursor(cursor, repo.LIST_KEY)
    filters = asdict(AuditFilter(open_groups_only=True))
    rows: list[repo.EventRow] = []
    async for scope in scopes:
        rows += await repo.list_events(scope.session, filters, limit + 1, after)
    rows.sort(key=repo.list_key, reverse=True)
    page, following = cursor_page(rows, limit, repo.list_key)
    return [_event(r) for r in page], following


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
