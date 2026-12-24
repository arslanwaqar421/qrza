"""Sign-in identities at providers (``auth_identities``, DB design 3.2).

An identity is found by its provider subject (the ID token's ``sub``) before any
user is known, through the definer function ``app.auth_identity_owner``; it is
written with its user in context, under row-level security.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncSession

GOOGLE = "google"
IDENTITY_TAKEN_CONSTRAINT = "auth_identities_provider_provider_subject_key"


async def owner(session: AsyncSession, provider: str, subject: str) -> uuid.UUID | None:
    """The user a linked identity of this provider and subject belongs to."""
    found: uuid.UUID | None = (
        await session.execute(
            text("SELECT app.auth_identity_owner(:provider, :subject)"),
            {"provider": provider, "subject": subject},
        )
    ).scalar_one()
    return found


async def insert_identity(
    session: AsyncSession,
    identity_id: uuid.UUID,
    provider: str,
    subject: str,
    provider_email: str | None,
) -> datetime:
    """Link an identity to the context user; its ``linked_at``."""
    linked_at: datetime = (
        await session.execute(
            text(
                "INSERT INTO auth_identities"
                " (id, user_id, provider, provider_subject, provider_email)"
                " VALUES (:id, app.current_user_id(), :provider, :subject, :email)"
                " RETURNING linked_at"
            ),
            {"id": identity_id, "provider": provider, "subject": subject, "email": provider_email},
        )
    ).scalar_one()
    return linked_at


@dataclass(frozen=True, slots=True)
class Identity:
    id: uuid.UUID
    provider: str
    subject: str
    provider_email: str | None
    linked_at: datetime
    unlinked_at: datetime | None


_COLUMNS = "id, provider, provider_subject, provider_email, linked_at, unlinked_at"


def _identity(row: Row[Any]) -> Identity:
    return Identity(
        id=row.id,
        provider=row.provider,
        subject=row.provider_subject,
        provider_email=row.provider_email,
        linked_at=row.linked_at,
        unlinked_at=row.unlinked_at,
    )


async def active_of(session: AsyncSession, provider: str) -> Identity | None:
    """The context user's active identity at this provider, if any."""
    row = (
        await session.execute(
            text(
                f"SELECT {_COLUMNS} FROM auth_identities"  # noqa: S608 - constant columns
                " WHERE user_id = app.current_user_id() AND provider = :provider"
                " AND unlinked_at IS NULL"
            ),
            {"provider": provider},
        )
    ).one_or_none()
    return None if row is None else _identity(row)


async def all_active(session: AsyncSession) -> list[Identity]:
    """The context user's active identities."""
    rows = await session.execute(
        text(
            f"SELECT {_COLUMNS} FROM auth_identities"  # noqa: S608 - constant columns
            " WHERE user_id = app.current_user_id() AND unlinked_at IS NULL"
            " ORDER BY linked_at, id"
        )
    )
    return [_identity(row) for row in rows]


async def find_own(session: AsyncSession, provider: str, subject: str) -> Identity | None:
    """The context user's row for this subject, linked or not."""
    row = (
        await session.execute(
            text(
                f"SELECT {_COLUMNS} FROM auth_identities"  # noqa: S608 - constant columns
                " WHERE user_id = app.current_user_id() AND provider = :provider"
                " AND provider_subject = :subject"
            ),
            {"provider": provider, "subject": subject},
        )
    ).one_or_none()
    return None if row is None else _identity(row)


async def count_other_active(session: AsyncSession, provider: str) -> int:
    """The context user's active identities at other providers."""
    count: int = (
        await session.execute(
            text(
                "SELECT count(*) FROM auth_identities WHERE user_id = app.current_user_id()"
                " AND provider <> :provider AND unlinked_at IS NULL"
            ),
            {"provider": provider},
        )
    ).scalar_one()
    return count


async def reactivate(
    session: AsyncSession, identity_id: uuid.UUID, provider_email: str | None
) -> datetime:
    """Link an earlier-unlinked row again; its new ``linked_at``."""
    linked_at: datetime = (
        await session.execute(
            text(
                "UPDATE auth_identities SET unlinked_at = NULL, linked_at = now(),"
                " provider_email = :email WHERE id = :id AND user_id = app.current_user_id()"
                " RETURNING linked_at"
            ),
            {"id": identity_id, "email": provider_email},
        )
    ).scalar_one()
    return linked_at


async def mark_unlinked(session: AsyncSession, identity_id: uuid.UUID) -> None:
    """Soft unlink: the row stays, so its subject stays taken."""
    await session.execute(
        text(
            "UPDATE auth_identities SET unlinked_at = now()"
            " WHERE id = :id AND user_id = app.current_user_id()"
        ),
        {"id": identity_id},
    )
