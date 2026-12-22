"""Reads and writes of ``workspace_invitations``.

Owners and Admins see and write their workspace's invitations under row-level
security. An invitee is not a member yet, so accepting first finds the
invitation through ``app.workspace_invitation_for_token`` (which also locks the
token until the transaction ends), then presents the token's hash in
``app.invitation_token_hash``: only then do the invitee policies show that one
invitation, and only while it can still be accepted. Only token hashes are
stored or read; nothing here returns one.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_COLUMNS = "id, kind, email, role, max_uses, use_count, status, expires_at, created_by, created_at"
LIST_LIMIT = 200


@dataclass(frozen=True, slots=True)
class InvitationRow:
    id: uuid.UUID
    kind: str
    email: str | None
    role: str
    max_uses: int | None
    use_count: int
    status: str
    expires_at: datetime
    created_by: uuid.UUID
    created_at: datetime


@dataclass(frozen=True, slots=True)
class TokenLookup:
    invitation_id: uuid.UUID
    workspace_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class PreviewRow:
    workspace_name: str
    inviter_name: str
    role: str
    kind: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class Terms:
    """What an acceptable invitation grants."""

    kind: str
    role: str
    created_by: uuid.UUID


def _invitation(row: Any) -> InvitationRow:
    return InvitationRow(
        id=row.id,
        kind=row.kind,
        email=row.email,
        role=row.role,
        max_uses=row.max_uses,
        use_count=row.use_count,
        status=row.status,
        expires_at=row.expires_at,
        created_by=row.created_by,
        created_at=row.created_at,
    )


async def insert(
    session: AsyncSession,
    invitation_id: uuid.UUID,
    *,
    kind: str,
    email: str | None,
    token_hash: bytes,
    role: str,
    max_uses: int | None,
    expires_in_days: int,
) -> InvitationRow:
    """created_by, status and use_count are set by the database. The expiry is
    counted from the database's now(), the same clock its 30-day check uses."""
    row = (
        await session.execute(
            text(
                "INSERT INTO workspace_invitations (id, workspace_id, kind, email, token_hash,"  # noqa: S608
                " role, max_uses, expires_at, created_by) VALUES (:id, app.current_workspace(),"
                " :kind, :email, :hash, :role, :max_uses, now() + make_interval(days => :days),"
                " app.current_user_id())"
                f" RETURNING {_COLUMNS}"
            ),
            {
                "id": invitation_id,
                "kind": kind,
                "email": email,
                "hash": token_hash,
                "role": role,
                "max_uses": max_uses,
                "days": expires_in_days,
            },
        )
    ).one()
    return _invitation(row)


async def list_recent(session: AsyncSession) -> list[InvitationRow]:
    rows = await session.execute(
        text(
            f"SELECT {_COLUMNS} FROM workspace_invitations"  # noqa: S608 - fixed columns
            " WHERE workspace_id = app.current_workspace()"
            " ORDER BY created_at DESC, id LIMIT :limit"
        ),
        {"limit": LIST_LIMIT},
    )
    return [_invitation(row) for row in rows]


async def revoke(session: AsyncSession, invitation_id: uuid.UUID) -> InvitationRow | None:
    row = (
        await session.execute(
            text(
                "UPDATE workspace_invitations SET status = 'revoked'"  # noqa: S608
                " WHERE id = :id AND workspace_id = app.current_workspace()"
                f" AND status = 'pending' RETURNING {_COLUMNS}"
            ),
            {"id": invitation_id},
        )
    ).one_or_none()
    return _invitation(row) if row is not None else None


async def get(session: AsyncSession, invitation_id: uuid.UUID) -> InvitationRow | None:
    row = (
        await session.execute(
            text(
                f"SELECT {_COLUMNS} FROM workspace_invitations"  # noqa: S608 - fixed columns
                " WHERE id = :id AND workspace_id = app.current_workspace()"
            ),
            {"id": invitation_id},
        )
    ).one_or_none()
    return _invitation(row) if row is not None else None


async def find_by_token(session: AsyncSession, token_hash: bytes) -> TokenLookup | None:
    """Which invitation and workspace a token names; locks the token for this
    transaction, so accepts of one token run one at a time."""
    row = (
        await session.execute(
            text("SELECT id, workspace_id FROM app.workspace_invitation_for_token(:hash)"),
            {"hash": token_hash},
        )
    ).one_or_none()
    if row is None:
        return None
    return TokenLookup(invitation_id=row.id, workspace_id=row.workspace_id)


async def present_token(session: AsyncSession, token_hash: bytes) -> None:
    """Name the presented token's hash for the rest of this transaction only."""
    await session.execute(
        text("SELECT set_config('app.invitation_token_hash', :hash, true)"),
        {"hash": token_hash.hex()},
    )


async def acceptable_terms(session: AsyncSession, invitation_id: uuid.UUID) -> Terms | None:
    """The presented invitation's terms, if the caller can accept it now."""
    row = (
        await session.execute(
            text(
                "SELECT kind, role, created_by FROM workspace_invitations"
                " WHERE id = :id AND token_hash = app.presented_invitation_hash()"
                " AND app.invitation_acceptable(id)"
            ),
            {"id": invitation_id},
        )
    ).one_or_none()
    if row is None:
        return None
    return Terms(kind=row.kind, role=row.role, created_by=row.created_by)


async def record_acceptance(session: AsyncSession, invitation_id: uuid.UUID) -> bool:
    """Count one use by the caller; the database stamps who, when and the status."""
    result = await session.execute(
        text(
            "UPDATE workspace_invitations SET use_count = use_count + 1"
            " WHERE id = :id AND token_hash = app.presented_invitation_hash()"
        ),
        {"id": invitation_id},
    )
    return bool(getattr(result, "rowcount", 0))


async def record_rejection(session: AsyncSession, invitation_id: uuid.UUID) -> bool:
    """The caller declines the presented email invitation; the database stamps who
    and when and counts no use."""
    result = await session.execute(
        text(
            "UPDATE workspace_invitations SET status = 'rejected'"
            " WHERE id = :id AND token_hash = app.presented_invitation_hash()"
            " AND kind = 'email'"
        ),
        {"id": invitation_id},
    )
    return bool(getattr(result, "rowcount", 0))


async def preview(session: AsyncSession, token_hash: bytes) -> PreviewRow | None:
    """The workspace, inviter, role, kind and expiry of a usable invitation."""
    row = (
        await session.execute(
            text(
                "SELECT workspace_name, inviter_name, role, kind, expires_at"
                " FROM app.workspace_invitation_preview(:hash)"
            ),
            {"hash": token_hash},
        )
    ).one_or_none()
    if row is None:
        return None
    return PreviewRow(
        workspace_name=row.workspace_name,
        inviter_name=row.inviter_name,
        role=row.role,
        kind=row.kind,
        expires_at=row.expires_at,
    )
