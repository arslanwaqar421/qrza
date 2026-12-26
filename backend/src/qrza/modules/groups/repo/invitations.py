"""Reads and writes of ``group_invitations``.

A group's managers see and write its invitations under row-level security. An
invitee takes part in nothing yet, so answering first finds the invitation
through ``app.group_invitation_for_token`` (which also locks the token until the
transaction ends), then presents the token's hash in
``app.group_invitation_token_hash``: only then do the invitee policies show and
let them answer that one invitation, and only while it can be taken up. Only
token hashes are stored or read; nothing here returns one.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from qrza.core.paging import KeyShape, KeyValue, after_key_first_descending, after_params

_COLUMNS = "id, invitee_email, status, expires_at, created_by, created_at, responded_at"


@dataclass(frozen=True, slots=True)
class InvitationRow:
    id: uuid.UUID
    email: str
    status: str
    expires_at: datetime
    created_by: uuid.UUID
    created_at: datetime
    responded_at: datetime | None


@dataclass(frozen=True, slots=True)
class TokenLookup:
    invitation_id: uuid.UUID
    workspace_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class PreviewRow:
    group_name: str
    workspace_name: str
    inviter_name: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class Terms:
    """What an acceptable invitation grants: a place in this group, from this inviter."""

    group_id: uuid.UUID
    created_by: uuid.UUID


def _invitation(row: Any) -> InvitationRow:
    return InvitationRow(
        id=row.id,
        email=str(row.invitee_email),
        status=row.status,
        expires_at=row.expires_at,
        created_by=row.created_by,
        created_at=row.created_at,
        responded_at=row.responded_at,
    )


async def email_is_deactivated(session: AsyncSession, email: str) -> bool:
    """The email belongs to a deactivated account tied to the current workspace."""
    found = (
        await session.execute(text("SELECT app.email_is_deactivated(:e)"), {"e": email})
    ).scalar_one()
    return bool(found)


async def insert(
    session: AsyncSession,
    invitation_id: uuid.UUID,
    group_id: uuid.UUID,
    *,
    email: str,
    token_hash: bytes,
) -> InvitationRow:
    """created_by, created_at, status and expires_at (7 days) are the database's."""
    row = (
        await session.execute(
            text(
                "INSERT INTO group_invitations (id, workspace_id, group_id, invitee_email,"  # noqa: S608
                " token_hash, expires_at, created_by) VALUES (:id, app.current_workspace(),"
                " :g, :email, :hash, now(), app.current_user_id())"
                f" RETURNING {_COLUMNS}"
            ),
            {"id": invitation_id, "g": group_id, "email": email, "hash": token_hash},
        )
    ).one()
    return _invitation(row)


async def expire_stale(session: AsyncSession, group_id: uuid.UUID, email: str) -> None:
    """Mark a pending invitation to this email that is past its expiry as expired."""
    await session.execute(
        text(
            "UPDATE group_invitations SET status = 'expired'"
            " WHERE group_id = :g AND workspace_id = app.current_workspace()"
            " AND invitee_email = :email AND status = 'pending' AND expires_at <= now()"
        ),
        {"g": group_id, "email": email},
    )


_SORT = ("created_at", "id")
#: The cursor key of ``list_page``, in ``_SORT`` order.
LIST_KEY: KeyShape = (datetime, uuid.UUID)


def list_key(row: InvitationRow) -> tuple[datetime, uuid.UUID]:
    return (row.created_at, row.id)


async def list_page(
    session: AsyncSession,
    group_id: uuid.UUID,
    limit: int,
    after: tuple[KeyValue, ...] | None = None,
) -> list[InvitationRow]:
    """``limit`` invitations, newest first, after the ``LIST_KEY`` key ``after``
    when given."""
    keyset = ""
    params: dict[str, Any] = {"g": group_id, "limit": limit}
    if after is not None:
        keyset = " AND " + after_key_first_descending(_SORT)
        params.update(after_params(after))
    rows = await session.execute(
        text(
            f"SELECT {_COLUMNS} FROM group_invitations"  # noqa: S608 - fixed columns
            " WHERE group_id = :g AND workspace_id = app.current_workspace()"
            f"{keyset} ORDER BY created_at DESC, id LIMIT :limit"
        ),
        params,
    )
    return [_invitation(row) for row in rows]


async def get(
    session: AsyncSession, group_id: uuid.UUID, invitation_id: uuid.UUID
) -> InvitationRow | None:
    row = (
        await session.execute(
            text(
                f"SELECT {_COLUMNS} FROM group_invitations"  # noqa: S608 - fixed columns
                " WHERE id = :id AND group_id = :g AND workspace_id = app.current_workspace()"
            ),
            {"id": invitation_id, "g": group_id},
        )
    ).one_or_none()
    return _invitation(row) if row is not None else None


async def revoke(session: AsyncSession, group_id: uuid.UUID, invitation_id: uuid.UUID) -> bool:
    result = await session.execute(
        text(
            "UPDATE group_invitations SET status = 'revoked'"
            " WHERE id = :id AND group_id = :g AND workspace_id = app.current_workspace()"
            " AND status = 'pending' AND expires_at > now()"
        ),
        {"id": invitation_id, "g": group_id},
    )
    return bool(getattr(result, "rowcount", 0))


async def preview(session: AsyncSession, token_hash: bytes) -> PreviewRow | None:
    row = (
        await session.execute(
            text(
                "SELECT group_name, workspace_name, inviter_name, expires_at"
                " FROM app.group_invitation_preview(:hash)"
            ),
            {"hash": token_hash},
        )
    ).one_or_none()
    if row is None:
        return None
    return PreviewRow(
        group_name=row.group_name,
        workspace_name=row.workspace_name,
        inviter_name=row.inviter_name,
        expires_at=row.expires_at,
    )


async def find_by_token(session: AsyncSession, token_hash: bytes) -> TokenLookup | None:
    """Which invitation and workspace a token names; locks the token for this
    transaction, so answers to one token run one at a time."""
    row = (
        await session.execute(
            text("SELECT id, workspace_id FROM app.group_invitation_for_token(:hash)"),
            {"hash": token_hash},
        )
    ).one_or_none()
    if row is None:
        return None
    return TokenLookup(invitation_id=row.id, workspace_id=row.workspace_id)


async def present_token(session: AsyncSession, token_hash: bytes) -> None:
    """Name the presented token's hash for the rest of this transaction only."""
    await session.execute(
        text("SELECT set_config('app.group_invitation_token_hash', :hash, true)"),
        {"hash": token_hash.hex()},
    )


async def is_open(session: AsyncSession, invitation_id: uuid.UUID) -> bool:
    """The presented invitation can still be taken up by the caller (any email)."""
    found = (
        await session.execute(text("SELECT app.group_invitation_open(:id)"), {"id": invitation_id})
    ).scalar_one()
    return bool(found)


async def acceptable_terms(session: AsyncSession, invitation_id: uuid.UUID) -> Terms | None:
    """The presented invitation's terms, if it is addressed to the caller's
    verified email and can be answered now."""
    row = (
        await session.execute(
            text(
                "SELECT group_id, created_by FROM group_invitations"
                " WHERE id = :id AND token_hash = app.presented_group_invitation_hash()"
                " AND app.group_invitation_acceptable(id)"
            ),
            {"id": invitation_id},
        )
    ).one_or_none()
    if row is None:
        return None
    return Terms(group_id=row.group_id, created_by=row.created_by)


async def record_answer(session: AsyncSession, invitation_id: uuid.UUID, status: str) -> bool:
    """'accepted' or 'rejected', by the caller; the database stamps who and when."""
    result = await session.execute(
        text(
            "UPDATE group_invitations SET status = :status"
            " WHERE id = :id AND token_hash = app.presented_group_invitation_hash()"
        ),
        {"id": invitation_id, "status": status},
    )
    return bool(getattr(result, "rowcount", 0))
