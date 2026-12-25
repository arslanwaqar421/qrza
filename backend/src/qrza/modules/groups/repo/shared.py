"""The groups the caller is a guest of, across workspaces.

``app.my_shared_groups`` reads only the participations of the user in context, so
this needs no workspace in the tenant context.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from qrza.core.paging import KeyShape, KeyValue, after_key, after_params


@dataclass(frozen=True, slots=True)
class SharedGroupRow:
    workspace_id: uuid.UUID
    workspace_name: str
    workspace_status: str
    currency: str
    settlement_policy: str
    group_id: uuid.UUID
    group_name: str
    group_status: str
    shared_by: str
    joined_at: datetime
    net: Decimal


_SORT = ("s.joined_at", "s.group_id")
#: The cursor key of ``list_mine``, in ``_SORT`` order.
LIST_KEY: KeyShape = (datetime, uuid.UUID)


def list_key(row: SharedGroupRow) -> tuple[datetime, uuid.UUID]:
    return (row.joined_at, row.group_id)


async def list_mine(
    session: AsyncSession, limit: int, after: tuple[KeyValue, ...] | None = None
) -> list[SharedGroupRow]:
    """``limit`` of the groups, last joined first, after the ``LIST_KEY`` key
    ``after`` when given."""
    keyset = f" WHERE {after_key(_SORT, descending=True)}" if after is not None else ""
    rows = await session.execute(
        text(
            "SELECT s.workspace_id, s.workspace_name, s.workspace_status, s.currency,"  # noqa: S608
            " s.settlement_policy, s.group_id, s.group_name, s.group_status, s.shared_by,"
            f" s.joined_at, s.net FROM app.my_shared_groups() s{keyset}"
            " ORDER BY s.joined_at DESC, s.group_id DESC LIMIT :limit"
        ),
        {"limit": limit, **(after_params(after) if after is not None else {})},
    )
    return [SharedGroupRow(*row) for row in rows]
