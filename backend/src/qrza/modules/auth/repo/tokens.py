"""Single-use email verification and password reset tokens (``auth_tokens``).

Only the SHA-256 of a token is stored. The database sets each token's expiry (24
hours for a verification, 30 minutes for a reset) and lets a token be used once,
while it is live, or have its expiry brought forward, which is how issuing a new
token retires the earlier ones of the same purpose.

Finding whose token was presented runs before any user is known, through the
definer function ``app.auth_token_owner``; every write runs with that user in
context, under row-level security.
"""

import uuid
from datetime import datetime
from typing import Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from qrza.core.ids import uuid7

Purpose = Literal["email_verification", "password_reset", "reactivation", "deletion_cancellation"]
EMAIL_VERIFICATION: Purpose = "email_verification"
PASSWORD_RESET: Purpose = "password_reset"  # noqa: S105 - a purpose, not a secret
REACTIVATION: Purpose = "reactivation"
DELETION_CANCELLATION: Purpose = "deletion_cancellation"

# Tickets belong to users who are not active, so each has its own lookup.
_TICKET_OWNER: dict[Purpose, str] = {
    REACTIVATION: "SELECT app.reactivation_ticket_owner(:hash)",
    DELETION_CANCELLATION: "SELECT app.deletion_ticket_owner(:hash)",
}


async def find_owner(
    session: AsyncSession, token_hash: bytes, purpose: Purpose
) -> uuid.UUID | None:
    """The user a live token of this purpose belongs to, if any: an active user for
    a verification or reset, a deactivated one for a reactivation ticket, one whose
    deletion can still be cancelled for a cancellation ticket."""
    if purpose in _TICKET_OWNER:
        found: uuid.UUID | None = (
            await session.execute(text(_TICKET_OWNER[purpose]), {"hash": token_hash})
        ).scalar_one_or_none()
        return found
    owner: uuid.UUID | None = (
        await session.execute(
            text("SELECT app.auth_token_owner(:hash, :purpose)"),
            {"hash": token_hash, "purpose": purpose},
        )
    ).scalar_one_or_none()
    return owner


async def retire_live(session: AsyncSession, purpose: Purpose) -> None:
    """End every unused, unexpired token of this purpose of the context user."""
    await session.execute(
        text(
            "UPDATE auth_tokens SET expires_at = now()"
            " WHERE user_id = app.current_user_id() AND purpose = :purpose"
            " AND used_at IS NULL AND expires_at > now()"
        ),
        {"purpose": purpose},
    )


async def insert(
    session: AsyncSession,
    token_hash: bytes,
    purpose: Purpose,
    *,
    email: str | None,
) -> None:
    """A new token of the context user; the database sets when it expires."""
    await session.execute(
        text(
            "INSERT INTO auth_tokens (id, user_id, purpose, token_hash, email)"
            " VALUES (:id, app.current_user_id(), :purpose, :hash, :email)"
        ),
        {"id": uuid7(), "purpose": purpose, "hash": token_hash, "email": email},
    )


async def redeem(session: AsyncSession, token_hash: bytes, purpose: Purpose) -> bool:
    """Mark the context user's live token used. False if it is not theirs, not of this
    purpose, already used or expired, or (for a verification) was sent to another
    address than their current email.

    The row lock serialises two redemptions of one token: the second re-checks
    ``used_at IS NULL`` after the first commits and matches nothing.
    """
    row = (
        await session.execute(
            text(
                "UPDATE auth_tokens t SET used_at = now()"
                " WHERE t.token_hash = :hash AND t.purpose = :purpose"
                " AND t.user_id = app.current_user_id()"
                " AND t.used_at IS NULL AND t.expires_at > now()"
                " AND (t.purpose <> 'email_verification'"
                "      OR t.email = (SELECT p.email FROM app.current_user_profile() p))"
                " RETURNING t.id"
            ),
            {"hash": token_hash, "purpose": purpose},
        )
    ).one_or_none()
    return row is not None


async def expiry(session: AsyncSession, token_hash: bytes) -> datetime:
    """When the context user's token expires (the database set it on insert)."""
    expires_at: datetime = (
        await session.execute(
            text(
                "SELECT expires_at FROM auth_tokens"
                " WHERE token_hash = :hash AND user_id = app.current_user_id()"
            ),
            {"hash": token_hash},
        )
    ).scalar_one()
    return expires_at
