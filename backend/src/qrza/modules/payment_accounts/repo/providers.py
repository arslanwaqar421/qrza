"""The platform's banks and wallets (``payment_providers``), read-only."""

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_COLUMNS = (
    "SELECT id, code, name, kind, logo_key, account_number_pattern, iban_supported,"
    " iban_bank_code, active FROM payment_providers"
)


@dataclass(frozen=True, slots=True)
class ProviderRow:
    id: uuid.UUID
    code: str
    name: str
    kind: str
    logo_key: str | None
    account_number_pattern: str
    iban_supported: bool
    iban_bank_code: str | None
    active: bool


def _provider(row: Any) -> ProviderRow:
    return ProviderRow(
        id=row.id,
        code=row.code,
        name=row.name,
        kind=row.kind,
        logo_key=row.logo_key,
        account_number_pattern=row.account_number_pattern,
        iban_supported=row.iban_supported,
        iban_bank_code=row.iban_bank_code,
        active=row.active,
    )


async def list_active(session: AsyncSession) -> list[ProviderRow]:
    result = await session.execute(text(f"{_COLUMNS} WHERE active ORDER BY sort_order, name"))
    return [_provider(r) for r in result.all()]


async def get(session: AsyncSession, provider_id: uuid.UUID) -> ProviderRow | None:
    result = await session.execute(text(f"{_COLUMNS} WHERE id = :id"), {"id": provider_id})
    row = result.one_or_none()
    return _provider(row) if row is not None else None
