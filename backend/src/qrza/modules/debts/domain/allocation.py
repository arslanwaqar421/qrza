"""Who owes whom for one expense, net first.

Each person's net is what they paid minus their share. People with a negative
net are debtors, people with a positive net are creditors, and nobody else gets
a debt. Each debtor's total (minus their net) is split across the creditors in
proportion to each creditor's net, rounded per debtor by largest remainder.

Rounding each debtor on its own can leave a creditor a minor unit above or below
their net, so a reconciliation step then moves single minor units within a
debtor's row (from an amount that was rounded up to one that was rounded down)
along the shortest path from a creditor who is over to one who is under, until
every creditor's column equals their net. Every debt therefore stays within one
minor unit of its exact proportion, every debtor pays exactly their net, and
every creditor receives exactly their net. Zero amounts are dropped.

Order is deterministic and independent of how the caller built its mappings:
people are ordered by UUID value, and that order breaks every tie.
"""

import uuid
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass

from qrza.core.money import CurrencyMismatchError, Money


class AllocationError(ValueError):
    """The payments and shares do not describe a valid expense."""


@dataclass(frozen=True, slots=True)
class Debt:
    debtor: uuid.UUID
    creditor: uuid.UUID
    amount: Money


def allocate_debts(
    payments: Mapping[uuid.UUID, Money], shares: Mapping[uuid.UUID, Money]
) -> list[Debt]:
    """Debts for one expense, ordered by debtor then creditor UUID."""
    if not payments:
        raise AllocationError("an expense needs at least one payer")
    if not shares:
        raise AllocationError("an expense needs at least one share")
    currency = next(iter(payments.values())).currency
    if any(m.currency != currency for m in (*payments.values(), *shares.values())):
        raise CurrencyMismatchError("payments and shares must be in one currency")
    if any(m.is_zero() for m in payments.values()):
        raise AllocationError("every payer must pay more than zero")
    paid = sum(m.minor_units for m in payments.values())
    if paid != sum(m.minor_units for m in shares.values()):
        raise AllocationError("payments and shares must add up to the same amount")

    people = sorted(payments.keys() | shares.keys(), key=lambda u: u.int)
    net = {u: _units(payments.get(u)) - _units(shares.get(u)) for u in people}
    debtors = [u for u in people if net[u] < 0]
    creditors = [u for u in people if net[u] > 0]
    owed = [-net[d] for d in debtors]
    due = [net[c] for c in creditors]

    rows = _round_rows(owed, due)
    _reconcile(rows, owed, due)
    return [
        Debt(d, c, Money(rows[i][j].units, currency))
        for i, d in enumerate(debtors)
        for j, c in enumerate(creditors)
        if rows[i][j].units > 0
    ]


@dataclass(slots=True)
class _Cell:
    units: int
    floor: int
    remainder: int  # numerator of the exact share's fractional part

    def can_give(self) -> bool:
        return self.units > self.floor

    def can_take(self) -> bool:
        return self.units == self.floor and self.remainder > 0


def _units(money: Money | None) -> int:
    return 0 if money is None else money.minor_units


def _round_rows(owed: list[int], due: list[int]) -> list[list[_Cell]]:
    """Largest remainder per debtor; ties go to the earlier creditor."""
    weight = sum(due)
    rows: list[list[_Cell]] = []
    for amount in owed:
        row = [_Cell(amount * c // weight, amount * c // weight, amount * c % weight) for c in due]
        leftover = amount - sum(cell.units for cell in row)
        order = sorted(range(len(row)), key=lambda j: (-row[j].remainder, j))
        for j in order[:leftover]:
            row[j].units += 1
        rows.append(row)
    return rows


def _reconcile(rows: list[list[_Cell]], owed: list[int], due: list[int]) -> None:
    """Move single units inside rows until every creditor column equals its net."""
    excess = [sum(row[j].units for row in rows) - due[j] for j in range(len(due))]
    while (source := next((j for j, e in enumerate(excess) if e > 0), None)) is not None:
        # Breadth-first over creditor columns; an edge j -> k goes through a debtor
        # whose cell j was rounded up and whose cell k was rounded down.
        came_from: dict[int, tuple[int, int]] = {source: (source, -1)}
        queue = deque([source])
        target = None
        while queue:
            j = queue.popleft()
            if excess[j] < 0:
                target = j
                break
            for i, row in enumerate(rows):
                if not row[j].can_give():
                    continue
                for k, cell in enumerate(row):
                    if k not in came_from and cell.can_take():
                        came_from[k] = (j, i)
                        queue.append(k)
        if target is None:  # impossible: a proportional matrix always rounds both ways
            raise AllocationError("could not balance the debts")
        k = target
        while k != source:
            j, i = came_from[k]
            rows[i][j].units -= 1
            rows[i][k].units += 1
            k = j
        excess[source] -= 1
        excess[target] += 1
    if any(sum(c.units for c in row) != o for row, o in zip(rows, owed, strict=True)):
        raise AllocationError("could not balance the debts")
