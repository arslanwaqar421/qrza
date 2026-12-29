"""Refresh-token sessions (``auth_sessions``) and their used tokens
(``auth_refresh_tokens``).

One session row is one sign-in on one device. Its refresh token rotates in place
on every use: a new hash replaces the current one, so the row id (the access
token's ``sid``) and its family stay the same for the life of the sign-in, and
the presented hash is kept in ``auth_refresh_tokens`` as used. Every token a
session ever rotated away is kept there until the session is deleted, so any of
them coming back, however many rotations later, is recognised as reuse. Only
SHA-256 hashes of tokens are stored.

The one exception to "a used token is reuse": a token rotated away moments ago,
whose successor is still the session's current token, may be presented again
(a lost response, two requests racing); ``rotated_moments_ago`` recognises it.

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


@dataclass(frozen=True, slots=True)
class LiveSession:
    id: uuid.UUID
    device_name: str | None
    platform: str | None
    user_agent: str | None
    ip_address: str | None
    created_at: datetime
    last_used_at: datetime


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
    """Swap in the new token if the presented one is still current and the session
    live, and record the presented one as used. False if it was not current.

    The row lock makes two concurrent rotations of the same token serialise: the
    second re-checks the WHERE clause after the first commits and matches nothing.
    """
    issued = (
        await session.execute(
            text(
                "SELECT last_used_at FROM auth_sessions"
                " WHERE id = :id AND user_id = app.current_user_id()"
                " AND refresh_token_hash = :presented"
                " AND revoked_at IS NULL AND expires_at > now() FOR UPDATE"
            ),
            {"id": session_id, "presented": presented_hash},
        )
    ).scalar_one_or_none()
    if issued is None:
        return False
    # last_used_at is when the presented token was issued (sign-in or last rotation).
    await session.execute(
        text(
            "INSERT INTO auth_refresh_tokens (token_hash, session_id, user_id, created_at)"
            " VALUES (:presented, :id, app.current_user_id(), :issued)"
        ),
        {"presented": presented_hash, "id": session_id, "issued": issued},
    )
    await session.execute(
        text(
            "UPDATE auth_sessions SET refresh_token_hash = :new, last_used_at = now(),"
            " ip_address = coalesce(CAST(:ip AS inet), ip_address) WHERE id = :id"
        ),
        {"id": session_id, "new": new_hash, "ip": ip_address},
    )
    return True


async def rotated_moments_ago(
    session: AsyncSession,
    session_id: uuid.UUID,
    presented_hash: bytes,
    successor_hash: bytes,
    window_seconds: int,
) -> bool:
    """The presented token was used within the last ``window_seconds``, the token
    that replaced it is still the session's current one, and the session is live."""
    row = (
        await session.execute(
            text(
                "SELECT 1 FROM auth_refresh_tokens t"
                " JOIN auth_sessions s ON s.id = t.session_id AND s.user_id = t.user_id"
                " WHERE t.token_hash = :presented AND t.session_id = :id"
                " AND t.user_id = app.current_user_id()"
                " AND t.used_at > now() - make_interval(secs => :window)"
                " AND s.refresh_token_hash = :successor"
                " AND s.revoked_at IS NULL AND s.expires_at > now()"
            ),
            {
                "presented": presented_hash,
                "id": session_id,
                "successor": successor_hash,
                "window": window_seconds,
            },
        )
    ).one_or_none()
    return row is not None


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


async def revoke_all_but_family(session: AsyncSession, session_id: uuid.UUID, reason: str) -> None:
    """Revoke every live session of the context user except ``session_id``'s family."""
    await session.execute(
        text(
            "UPDATE auth_sessions SET revoked_at = now(), revoked_reason = :reason"
            " WHERE user_id = app.current_user_id() AND revoked_at IS NULL"
            " AND family_id IS DISTINCT FROM"
            " (SELECT s.family_id FROM auth_sessions s WHERE s.id = :id)"
        ),
        {"id": session_id, "reason": reason},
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


@dataclass(frozen=True, slots=True)
class EarlierSignIn:
    user_agent: str | None
    ip_address: str | None


async def familiar_candidates(
    session: AsyncSession, new_session_id: uuid.UUID, days: int
) -> list[EarlierSignIn]:
    """The context user's earlier sessions used in the last ``days`` that can make a
    sign-in familiar: live, expired, or ended by signing out or deactivating.

    Only sessions created before the new one count, so sign-ins made at the same
    time cannot vouch for each other: the first of them is always compared with
    what was there before."""
    rows = (
        await session.execute(
            text(
                "SELECT DISTINCT s.user_agent, host(s.ip_address) AS ip FROM auth_sessions s"
                " JOIN auth_sessions n ON n.id = :id AND n.user_id = s.user_id"
                " WHERE s.user_id = app.current_user_id()"
                " AND (s.created_at, s.id) < (n.created_at, n.id)"
                " AND s.last_used_at > now() - make_interval(days => :days)"
                " AND (s.revoked_at IS NULL OR s.revoked_reason IN ('logout', 'deactivated'))"
            ),
            {"id": new_session_id, "days": days},
        )
    ).all()
    return [EarlierSignIn(user_agent=row.user_agent, ip_address=row.ip) for row in rows]


async def list_live(session: AsyncSession) -> list[LiveSession]:
    """The context user's live sessions, the most recently used first."""
    rows = (
        await session.execute(
            text(
                "SELECT id, device_name, platform, user_agent, host(ip_address) AS ip,"
                " created_at, last_used_at FROM auth_sessions"
                " WHERE user_id = app.current_user_id()"
                " AND revoked_at IS NULL AND expires_at > now()"
                " ORDER BY last_used_at DESC, id DESC"
            )
        )
    ).all()
    return [
        LiveSession(
            id=row.id,
            device_name=row.device_name,
            platform=row.platform,
            user_agent=row.user_agent,
            ip_address=row.ip,
            created_at=row.created_at,
            last_used_at=row.last_used_at,
        )
        for row in rows
    ]


async def signed_in_since(session: AsyncSession, session_id: uuid.UUID, seconds: int) -> bool:
    """The context user's live session began (a sign-in, not a refresh) at most
    ``seconds`` ago. Refreshing rotates a session in place and never moves this."""
    row = (
        await session.execute(
            text(
                "SELECT 1 FROM auth_sessions WHERE id = :id AND user_id = app.current_user_id()"
                " AND revoked_at IS NULL AND expires_at > now()"
                " AND created_at > now() - make_interval(secs => :seconds)"
            ),
            {"id": session_id, "seconds": seconds},
        )
    ).one_or_none()
    return row is not None
