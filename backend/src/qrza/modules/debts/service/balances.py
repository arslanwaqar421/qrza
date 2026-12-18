"""Group balances and open debts, as the caller is allowed to see them.

Everything runs on the caller's session (their tenant context); row-level
security alone decides what is visible. Oversight is the caller's context to
set, never this code's.
"""

import uuid
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from qrza.core.money import Money, MoneyError, currency_exponent, scaled_integer
from qrza.modules.debts.domain.balances import Balance, OpenDebt
from qrza.modules.debts.repo import balances as repo


def _units(value: Decimal, currency: str) -> int:
    units = scaled_integer(value, currency_exponent(currency))
    if units is None:  # numeric(18, 2) in a supported currency is always whole
        raise MoneyError("a stored amount has more decimals than its currency")
    return units


async def group_balances(session: AsyncSession, group_id: uuid.UUID) -> list[Balance]:
    """Each person's net over the group's open debts that the caller can see.

    For a participant (or an Owner/Admin with oversight on) that is every open
    debt, so the nets add up to zero. Someone outside the group sees only debts
    they are a party to, and someone with no access sees nothing.
    """
    rows = await repo.group_nets(session, group_id)
    return [Balance(r.user_id, r.currency, _units(r.net, r.currency)) for r in rows]


async def balance_between(
    session: AsyncSession, group_id: uuid.UUID, user_a: uuid.UUID, user_b: uuid.UUID
) -> Balance | None:
    """``user_a``'s net with ``user_b`` alone: positive when ``user_b`` owes ``user_a``.

    None when the caller can see no open debt between them.
    """
    rows = await repo.pair_nets(session, group_id, user_a, user_b)
    if not rows:
        return None
    if len(rows) > 1:  # a group's debts share the workspace's one currency
        raise MoneyError("the debts between two people are in more than one currency")
    row = rows[0]
    return Balance(user_a, row.currency, _units(row.net, row.currency))


async def user_debts(
    session: AsyncSession, group_id: uuid.UUID, involving: uuid.UUID | None = None
) -> list[OpenDebt]:
    """Open and partly settled debts of the group the caller can see, oldest first,
    optionally only those where ``involving`` is the debtor or the creditor."""
    rows = await repo.open_debts(session, group_id, involving)
    return [
        OpenDebt(
            r.id,
            r.expense_id,
            r.debtor_user_id,
            r.creditor_user_id,
            Money(_units(r.original_amount, r.currency), r.currency),
            Money(_units(r.outstanding_amount, r.currency), r.currency),
            r.status,
        )
        for r in rows
    ]
