"""Sign-in identities at providers (``auth_identities``, DB design 3.2).

An identity is found by its provider subject (the ID token's ``sub``) before any
user is known, through the definer function ``app.auth_identity_owner``; it is
written with its user in context, under row-level security.
"""

import uuid

from sqlalchemy import text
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
) -> None:
    """Link an identity to the context user."""
    await session.execute(
        text(
            "INSERT INTO auth_identities (id, user_id, provider, provider_subject, provider_email)"
            " VALUES (:id, app.current_user_id(), :provider, :subject, :email)"
        ),
        {"id": identity_id, "provider": provider, "subject": subject, "email": provider_email},
    )
