"""Refresh-token sessions (``auth_sessions``).

One row is one sign-in on one device. Its refresh token rotates in place on every
use: the presented token's hash moves to ``previous_token_hash`` and a new hash
takes its place, so the row id (the access token's ``sid``) and its family stay
the same for the life of the sign-in. Only SHA-256 hashes of tokens are stored.

Lookups by token hash run before any user is known, so they go through the
definer function ``app.auth_session_for_refresh``; every write runs with the
session's user in context, under row-level security.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(frozen=True, slots=True)
class RefreshLookup:
    session_id: uuid.UUID
    user_id: uuid.UUID
    family_id: uuid.UUID
    expires_at: datetime
    revoked_at: datetime | None
    is_current: bool


async def create_session(
    session: AsyncSession,
    session_id: uuid.UUID,
    token_hash: bytes,
    expires_at: datetime,
    *,
    ip_address: str | None,
    user_agent: str | None,
) -> None:
    await session.execute(
        text(
            "INSERT INTO auth_sessions (id, user_id, family_id, refresh_token_hash,"
            " ip_address, user_agent, expires_at) VALUES (:id, app.current_user_id(), :id,"
            " :hash, CAST(:ip AS inet), :ua, :expires)"
        ),
        {
            "id": session_id,
            "hash": token_hash,
            "ip": ip_address,
            "ua": user_agent,
            "expires": expires_at,
        },
    )


async def find_by_token_hash(session: AsyncSession, token_hash: bytes) -> RefreshLookup | None:
    row = (
        await session.execute(
            text(
                "SELECT id, user_id, family_id, expires_at, revoked_at, is_current"
                " FROM app.auth_session_for_refresh(:hash)"
            ),
            {"hash": token_hash},
        )
    ).one_or_none()
    if row is None:
        return None
    return RefreshLookup(
        session_id=row.id,
        user_id=row.user_id,
        family_id=row.family_id,
        expires_at=row.expires_at,
        revoked_at=row.revoked_at,
        is_current=row.is_current,
    )


async def rotate(
    session: AsyncSession,
    session_id: uuid.UUID,
    presented_hash: bytes,
    new_hash: bytes,
    ip_address: str | None,
) -> bool:
    """Swap in the new token if the presented one is still current and the session live.

    The row lock makes two concurrent rotations of the same token serialise: the
    second re-checks the WHERE clause after the first commits and matches nothing.
    """
    result = await session.execute(
        text(
            "UPDATE auth_sessions SET previous_token_hash = refresh_token_hash,"
            " refresh_token_hash = :new, last_used_at = now(),"
            " ip_address = coalesce(CAST(:ip AS inet), ip_address)"
            " WHERE id = :id AND refresh_token_hash = :presented"
            " AND revoked_at IS NULL AND expires_at > now() RETURNING id"
        ),
        {"id": session_id, "new": new_hash, "presented": presented_hash, "ip": ip_address},
    )
    return result.one_or_none() is not None


async def revoke_family(session: AsyncSession, family_id: uuid.UUID, reason: str) -> None:
    await session.execute(
        text(
            "UPDATE auth_sessions SET revoked_at = now(), revoked_reason = :reason"
            " WHERE family_id = :family AND user_id = app.current_user_id()"
            " AND revoked_at IS NULL"
        ),
        {"family": family_id, "reason": reason},
    )


async def revoke_session_family(session: AsyncSession, session_id: uuid.UUID, reason: str) -> None:
    await session.execute(
        text(
            "UPDATE auth_sessions SET revoked_at = now(), revoked_reason = :reason"
            " WHERE user_id = app.current_user_id() AND revoked_at IS NULL"
            " AND family_id = (SELECT s.family_id FROM auth_sessions s WHERE s.id = :id)"
        ),
        {"id": session_id, "reason": reason},
    )


async def revoke_all(session: AsyncSession, reason: str) -> None:
    await session.execute(
        text(
            "UPDATE auth_sessions SET revoked_at = now(), revoked_reason = :reason"
            " WHERE user_id = app.current_user_id() AND revoked_at IS NULL"
        ),
        {"reason": reason},
    )


async def is_live(session: AsyncSession, session_id: uuid.UUID) -> bool:
    """The session belongs to the context user, is not revoked and has not expired."""
    row = (
        await session.execute(
            text(
                "SELECT 1 FROM auth_sessions WHERE id = :id AND user_id = app.current_user_id()"
                " AND revoked_at IS NULL AND expires_at > now()"
            ),
            {"id": session_id},
        )
    ).one_or_none()
    return row is not None
