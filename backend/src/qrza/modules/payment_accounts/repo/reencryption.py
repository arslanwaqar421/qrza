"""Every owner's sealed numbers, for the re-encryption job only (migration 0066).
The functions answer only with no user in context, and hold ciphertext only."""

import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(frozen=True, slots=True)
class SealedAccount:
    id: uuid.UUID
    user_id: uuid.UUID
    key_id: int
    account_number_ct: bytes
    iban_ct: bytes | None


async def key_usage(session: AsyncSession) -> dict[int, int]:
    """Key id to the number of accounts it seals, deactivated ones included."""
    rows = await session.execute(
        text("SELECT key_id, accounts FROM app.payment_account_key_usage()")
    )
    return {r.key_id: int(r.accounts) for r in rows}


async def not_sealed_with(
    session: AsyncSession, key_id: int, after: uuid.UUID | None, limit: int
) -> list[SealedAccount]:
    rows = await session.execute(
        text(
            "SELECT id, user_id, key_id, account_number_ct, iban_ct"
            " FROM app.payment_accounts_to_reseal(:key, :after, :limit)"
        ),
        {"key": key_id, "after": after, "limit": limit},
    )
    return [
        SealedAccount(
            id=r.id,
            user_id=r.user_id,
            key_id=r.key_id,
            account_number_ct=bytes(r.account_number_ct),
            iban_ct=bytes(r.iban_ct) if r.iban_ct is not None else None,
        )
        for r in rows
    ]


async def reseal(
    session: AsyncSession,
    old: SealedAccount,
    *,
    key_id: int,
    number_ct: bytes,
    iban_ct: bytes | None,
) -> bool:
    """False when the account is no longer sealed with the key it was read under."""
    done = await session.scalar(
        text("SELECT app.reseal_payment_account(:id, :old, :new, :number, :iban)"),
        {"id": old.id, "old": old.key_id, "new": key_id, "number": number_ct, "iban": iban_ct},
    )
    return bool(done)
