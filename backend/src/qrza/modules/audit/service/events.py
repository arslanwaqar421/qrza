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


async def record_oversight_read(scope: WorkspaceScope, group_id: uuid.UUID | None) -> None:
    """One event per read under oversight, in the reading transaction."""
    name = await repo.actor_name(scope.session, scope.user_id) or "Someone"
    what = "the group" if group_id else "the workspace's groups"
    await repo.insert_event(
        scope.session,
        action=OVERSIGHT_READ,
        workspace_id=scope.workspace_id,
        actor_id=scope.user_id,
        group_id=group_id,
        entity_type="group" if group_id else "workspace",
        entity_id=group_id or scope.workspace_id,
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
