"""What one workspace adds to the caller's home screen, on the caller's session.

As for the reports, every query runs with the caller's tenant context and never
under oversight, so row-level security keeps it to the groups they take part in.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from qrza.core.sql import display_name_sql

#: The most payments to confirm one home screen lists.
WAITING_MAX = 20


@dataclass(frozen=True, slots=True)
class GroupRow:
    group_id: uuid.UUID
    group_name: str
    image_id: uuid.UUID | None
    group_status: str
    net: Decimal
    last_activity_at: datetime


@dataclass(frozen=True, slots=True)
class WaitingRow:
    settlement_id: uuid.UUID
    group_id: uuid.UUID
    group_name: str
    payer_id: uuid.UUID
    payer_name: str | None
    payer_avatar_id: uuid.UUID | None
    amount: Decimal
    currency: str
    created_at: datetime


# GREATEST ignores a NULL, so a group nothing happened in dates from its creation.
_MY_GROUPS = text(
    "SELECT g.id, g.name, g.image_file_id, g.status,"
    " (SELECT coalesce(sum(CASE WHEN d.creditor_user_id = app.current_user_id()"
    "    THEN d.outstanding_amount ELSE -d.outstanding_amount END), 0)"
    "  FROM debts d WHERE d.workspace_id = g.workspace_id AND d.group_id = g.id"
    "  AND d.status IN ('open', 'partially_settled')"
    "  AND app.current_user_id() IN (d.debtor_user_id, d.creditor_user_id)) AS net,"
    " greatest(g.created_at,"
    "  (SELECT max(e.created_at) FROM expenses e"
    "   WHERE e.workspace_id = g.workspace_id AND e.group_id = g.id),"
    "  (SELECT max(s.created_at) FROM settlements s"
    "   WHERE s.workspace_id = g.workspace_id AND s.group_id = g.id)) AS last_activity_at"
    " FROM groups g WHERE g.workspace_id = app.current_workspace()"
)

_WAITING = text(
    "SELECT s.id, s.group_id, g.name AS group_name, s.payer_user_id,"  # noqa: S608
    f" {display_name_sql('u', 's.payer_user_id', 's.group_id')} AS payer_name,"
    " app.user_avatar(s.payer_user_id) AS payer_avatar_id, s.amount, s.currency, s.created_at"
    " FROM settlements s JOIN groups g ON g.id = s.group_id AND g.status = 'active'"
    " LEFT JOIN users u ON u.id = s.payer_user_id"
    " WHERE s.workspace_id = app.current_workspace()"
    " AND s.recipient_user_id = app.current_user_id() AND s.status = 'pending'"
    " ORDER BY s.created_at DESC, s.id DESC LIMIT :limit"
)


async def my_groups(session: AsyncSession) -> list[GroupRow]:
    """The groups the caller takes part in, with their own net in each."""
    return [GroupRow(*row) for row in await session.execute(_MY_GROUPS)]


async def group_names(session: AsyncSession) -> dict[uuid.UUID, str]:
    rows = await session.execute(
        text("SELECT g.id, g.name FROM groups g WHERE g.workspace_id = app.current_workspace()")
    )
    return {row.id: str(row.name) for row in rows}


async def waiting_for_me(session: AsyncSession) -> list[WaitingRow]:
    """Payments to the caller they have not answered, newest first, in groups
    where they still can."""
    rows = await session.execute(_WAITING, {"limit": WAITING_MAX})
    return [
        WaitingRow(
            settlement_id=r.id,
            group_id=r.group_id,
            group_name=r.group_name,
            payer_id=r.payer_user_id,
            payer_name=r.payer_name,
            payer_avatar_id=r.payer_avatar_id,
            amount=r.amount,
            currency=str(r.currency),
            created_at=r.created_at,
        )
        for r in rows
    ]
