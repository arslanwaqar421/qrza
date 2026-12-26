"""Reads and writes of users and their personal workspace for sign-up and sign-in.

Every function runs in the caller's transaction with the caller's tenant
context, so row-level security checks each row. ``qrza_app`` cannot read
``users.password_hash`` or most profile columns directly: sign-in reads the hash
through ``app.auth_user_for_login`` and the caller's own profile comes from
``app.current_user_profile()``.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

EMAIL_TAKEN_CONSTRAINT = "users_email_key"


@dataclass(frozen=True, slots=True)
class LoginRow:
    user_id: uuid.UUID
    password_hash: str | None
    status: str


@dataclass(frozen=True, slots=True)
class OwnProfile:
    """The caller's own users row, every column but the password hash. The one
    read path for it: sign-in, token checks and GET /me all use this."""

    id: uuid.UUID
    email: str | None
    email_verified_at: datetime | None
    display_name: str
    phone_e164: str | None
    status: str
    token_version: int
    onboarding_completed_at: datetime | None
    last_active_workspace_id: uuid.UUID | None
    locale: str
    created_at: datetime
    updated_at: datetime
    avatar_id: uuid.UUID | None


async def insert_user(
    session: AsyncSession,
    user_id: uuid.UUID,
    email: str,
    password_hash: str | None,
    display_name: str,
) -> None:
    """The context user's row; no password hash for an account made with a provider."""
    await session.execute(
        text(
            "INSERT INTO users (id, email, password_hash, display_name)"
            " VALUES (:id, :email, :hash, :name)"
        ),
        {"id": user_id, "email": email, "hash": password_hash, "name": display_name},
    )


async def insert_personal_workspace(
    session: AsyncSession, workspace_id: uuid.UUID, name: str
) -> None:
    """The caller's personal workspace, in PKR, with the caller as its Owner."""
    await session.execute(
        text(
            "INSERT INTO workspaces (id, type, name, base_currency, owner_user_id,"
            " personal_owner_id, created_by) VALUES (:id, 'personal', :name, 'PKR',"
            " app.current_user_id(), app.current_user_id(), app.current_user_id())"
        ),
        {"id": workspace_id, "name": name},
    )
    await session.execute(
        text(
            "INSERT INTO workspace_members (workspace_id, user_id, role, joined_via)"
            " VALUES (:ws, app.current_user_id(), 'owner', 'created')"
        ),
        {"ws": workspace_id},
    )
    await session.execute(
        text("UPDATE users SET last_active_workspace_id = :ws WHERE id = app.current_user_id()"),
        {"ws": workspace_id},
    )


async def find_login(session: AsyncSession, email: str) -> LoginRow | None:
    row = (
        await session.execute(
            text("SELECT id, password_hash, status FROM app.auth_user_for_login(:email)"),
            {"email": email},
        )
    ).one_or_none()
    if row is None:
        return None
    return LoginRow(user_id=row.id, password_hash=row.password_hash, status=row.status)


async def own_profile(session: AsyncSession) -> OwnProfile | None:
    """The session user's own profile, or None when the context has no such user."""
    row = (
        await session.execute(
            text(
                "SELECT id, email, email_verified_at, display_name, phone_e164, status,"
                " token_version, onboarding_completed_at, last_active_workspace_id, locale,"
                " created_at, updated_at, app.user_avatar(id) AS avatar_id"
                " FROM app.current_user_profile()"
            )
        )
    ).one_or_none()
    if row is None:
        return None
    return OwnProfile(
        id=row.id,
        email=row.email,
        email_verified_at=row.email_verified_at,
        display_name=row.display_name,
        phone_e164=row.phone_e164,
        status=row.status,
        token_version=row.token_version,
        onboarding_completed_at=row.onboarding_completed_at,
        last_active_workspace_id=row.last_active_workspace_id,
        locale=row.locale,
        created_at=row.created_at,
        updated_at=row.updated_at,
        avatar_id=row.avatar_id,
    )


async def mark_password_change(session: AsyncSession) -> None:
    """Mark this transaction's password write as a change by the user, so the
    database records their security notification (migration 0026)."""
    await session.execute(text("SELECT set_config('qrza.password_change', 'on', true)"))


async def replace_password_hash(session: AsyncSession, password_hash: str) -> None:
    await session.execute(
        text("UPDATE users SET password_hash = :hash WHERE id = app.current_user_id()"),
        {"hash": password_hash},
    )


async def set_token_version(session: AsyncSession, token_version: int) -> None:
    """The database refuses a lower value, so revoked access tokens never come back."""
    await session.execute(
        text("UPDATE users SET token_version = :tv WHERE id = app.current_user_id()"),
        {"tv": token_version},
    )


async def mark_email_verified(session: AsyncSession) -> None:
    """Stamp the context user's email as verified. The database accepts it only in
    the transaction that redeemed a verification token for that email."""
    await session.execute(
        text("UPDATE users SET email_verified_at = now() WHERE id = app.current_user_id()")
    )


async def lock_own_row(session: AsyncSession) -> None:
    """Lock the context user's row until the transaction ends, so work that must not
    run twice at once for one user (issuing a single-use token) takes turns."""
    await session.execute(text("SELECT id FROM users WHERE id = app.current_user_id() FOR UPDATE"))


async def has_open_balances(session: AsyncSession) -> bool:
    """The context user owes or is owed on an open debt, or is a party to a pending
    settlement, in any workspace (a definer function that answers only for them)."""
    found = (await session.execute(text("SELECT app.user_has_open_balances()"))).scalar_one()
    return bool(found)


async def owns_active_organization(session: AsyncSession) -> bool:
    """The context user owns an organization workspace that is not archived."""
    found = (await session.execute(text("SELECT app.owns_active_organization()"))).scalar_one()
    return bool(found)


async def own_deletion_at(session: AsyncSession) -> datetime | None:
    """When the context user's requested deletion takes effect (30 days after the
    request, as the database counts them); None if none was requested."""
    deletion_at: datetime | None = (
        await session.execute(text("SELECT app.own_deletion_at()"))
    ).scalar_one_or_none()
    return deletion_at


async def set_status(session: AsyncSession, status: str) -> None:
    """Move the context user between ``active`` and ``deactivated`` or
    ``deletion_requested``. The database accepts only those changes, each under its
    own conditions (no open balances; a redeemed ticket; migration 0054)."""
    await session.execute(
        text("UPDATE users SET status = :status WHERE id = app.current_user_id()"),
        {"status": status},
    )
