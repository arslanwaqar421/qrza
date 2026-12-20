"""``payment_accounts`` rows. Row-level security decides whose accounts the
caller sees (their own; in a workspace, active accounts of someone they owe);
every query here also names the owner it expects."""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_COLUMNS = (
    "SELECT a.id, a.user_id, a.provider_id, p.code AS provider_code,"
    " p.name AS provider_name, p.kind AS provider_kind, a.account_type, a.account_title,"
    " a.last4, a.iban_ct IS NOT NULL AS has_iban, a.nickname, a.is_default, a.status,"
    " a.version, a.created_at, a.updated_at"
    " FROM payment_accounts a JOIN payment_providers p ON p.id = a.provider_id"
)
_ORDER = " ORDER BY a.status = 'active' DESC, a.is_default DESC, a.created_at, a.id"

# The only columns a change may set, mapped to fixed SQL.
_UPDATABLE = {
    "account_title": "account_title = :account_title",
    "nickname": "nickname = :nickname",
}

UNIQUE_NUMBER = "uq_payment_accounts_number"


@dataclass(frozen=True, slots=True)
class Sealed:
    """What the database keeps instead of the number and IBAN."""

    account_number_ct: bytes
    iban_ct: bytes | None
    key_id: int
    last4: str
    blind_index: bytes


@dataclass(frozen=True, slots=True)
class Secret:
    account_number_ct: bytes
    iban_ct: bytes | None
    key_id: int
    last4: str


@dataclass(frozen=True, slots=True)
class AccountRow:
    """An account, masked to its last four digits."""

    id: uuid.UUID
    user_id: uuid.UUID
    provider_id: uuid.UUID
    provider_code: str
    provider_name: str
    provider_kind: str
    account_type: str
    account_title: str
    last4: str
    has_iban: bool
    nickname: str | None
    is_default: bool
    status: str
    version: int
    created_at: datetime
    updated_at: datetime


def _account(row: Any) -> AccountRow:
    return AccountRow(
        id=row.id,
        user_id=row.user_id,
        provider_id=row.provider_id,
        provider_code=row.provider_code,
        provider_name=row.provider_name,
        provider_kind=row.provider_kind,
        account_type=row.account_type,
        account_title=row.account_title,
        last4=row.last4,
        has_iban=row.has_iban,
        nickname=row.nickname,
        is_default=row.is_default,
        status=row.status,
        version=row.version,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


async def list_for(
    session: AsyncSession, user_id: uuid.UUID, *, active_only: bool
) -> list[AccountRow]:
    where = " WHERE a.user_id = :u" + (" AND a.status = 'active'" if active_only else "")
    result = await session.execute(text(_COLUMNS + where + _ORDER), {"u": user_id})
    return [_account(r) for r in result.all()]


async def get(
    session: AsyncSession, user_id: uuid.UUID, account_id: uuid.UUID, *, lock: bool = False
) -> AccountRow | None:
    sql = _COLUMNS + " WHERE a.id = :id AND a.user_id = :u" + (" FOR UPDATE OF a" if lock else "")
    row = (await session.execute(text(sql), {"id": account_id, "u": user_id})).one_or_none()
    return _account(row) if row is not None else None


async def secret(
    session: AsyncSession, user_id: uuid.UUID, account_id: uuid.UUID, *, active_only: bool
) -> Secret | None:
    sql = (
        "SELECT account_number_ct, iban_ct, key_id, last4 FROM payment_accounts"
        " WHERE id = :id AND user_id = :u AND (status = 'active' OR NOT :active_only)"
    )
    params = {"id": account_id, "u": user_id, "active_only": active_only}
    row = (await session.execute(text(sql), params)).one_or_none()
    if row is None:
        return None
    return Secret(
        account_number_ct=bytes(row.account_number_ct),
        iban_ct=bytes(row.iban_ct) if row.iban_ct is not None else None,
        key_id=row.key_id,
        last4=row.last4,
    )


async def count_active(session: AsyncSession, user_id: uuid.UUID) -> int:
    result = await session.execute(
        text("SELECT count(*) FROM payment_accounts WHERE user_id = :u AND status = 'active'"),
        {"u": user_id},
    )
    return int(result.scalar_one())


async def lock_owner(session: AsyncSession, user_id: uuid.UUID) -> None:
    """Serialise one user's account changes (the limit and the single default)."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended('payment_accounts:' || :u, 0))"),
        {"u": str(user_id)},
    )


async def insert(
    session: AsyncSession,
    *,
    account_id: uuid.UUID,
    user_id: uuid.UUID,
    provider_id: uuid.UUID,
    account_type: str,
    account_title: str,
    nickname: str | None,
    sealed: Sealed,
    is_default: bool,
) -> None:
    await session.execute(
        text(
            "INSERT INTO payment_accounts (id, user_id, provider_id, account_type,"
            " account_title, account_number_ct, iban_ct, key_id, last4, number_blind_index,"
            " nickname, is_default) VALUES (:id, :u, :provider, :type, :title, :number_ct,"
            " :iban_ct, :key_id, :last4, :blind, :nickname, :is_default)"
        ),
        {
            "id": account_id,
            "u": user_id,
            "provider": provider_id,
            "type": account_type,
            "title": account_title,
            "number_ct": sealed.account_number_ct,
            "iban_ct": sealed.iban_ct,
            "key_id": sealed.key_id,
            "last4": sealed.last4,
            "blind": sealed.blind_index,
            "nickname": nickname,
            "is_default": is_default,
        },
    )


async def update(
    session: AsyncSession,
    user_id: uuid.UUID,
    account_id: uuid.UUID,
    version: int,
    changes: Mapping[str, str | None],
) -> bool:
    """Apply changes if the row is still at ``version``; False otherwise."""
    assignments = [_UPDATABLE[column] for column in changes]
    result = await session.execute(
        text(
            f"UPDATE payment_accounts SET {', '.join(assignments)},"  # noqa: S608 - fixed SQL
            " version = version + 1 WHERE id = :id AND user_id = :u AND version = :version"
            " AND status = 'active'"
        ),
        {"id": account_id, "u": user_id, "version": version, **changes},
    )
    return bool(getattr(result, "rowcount", 0))


async def clear_default(session: AsyncSession, user_id: uuid.UUID) -> None:
    await session.execute(
        text(
            "UPDATE payment_accounts SET is_default = false, version = version + 1"
            " WHERE user_id = :u AND is_default"
        ),
        {"u": user_id},
    )


async def make_default(session: AsyncSession, user_id: uuid.UUID, account_id: uuid.UUID) -> bool:
    result = await session.execute(
        text(
            "UPDATE payment_accounts SET is_default = true, version = version + 1"
            " WHERE id = :id AND user_id = :u AND status = 'active'"
        ),
        {"id": account_id, "u": user_id},
    )
    return bool(getattr(result, "rowcount", 0))


async def deactivate(session: AsyncSession, user_id: uuid.UUID, account_id: uuid.UUID) -> bool:
    result = await session.execute(
        text(
            "UPDATE payment_accounts SET status = 'deactivated', is_default = false,"
            " deactivated_at = now(), version = version + 1"
            " WHERE id = :id AND user_id = :u AND status = 'active'"
        ),
        {"id": account_id, "u": user_id},
    )
    return bool(getattr(result, "rowcount", 0))


async def newest_active(session: AsyncSession, user_id: uuid.UUID) -> uuid.UUID | None:
    result = await session.execute(
        text(
            "SELECT id FROM payment_accounts WHERE user_id = :u AND status = 'active'"
            " ORDER BY created_at DESC, id DESC LIMIT 1"
        ),
        {"u": user_id},
    )
    found = result.scalar_one_or_none()
    return found if isinstance(found, uuid.UUID) else None


async def may_view(session: AsyncSession, user_id: uuid.UUID) -> bool:
    """The caller may see this user's accounts in the current workspace."""
    result = await session.execute(
        text("SELECT app.can_view_payment_accounts_of(:u)"), {"u": user_id}
    )
    return bool(result.scalar_one())
