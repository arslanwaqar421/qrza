"""What people in a group owe each other, read from their open debts.

A net is signed whole minor units: positive when the person is owed money,
negative when they owe it. ``Money`` stays non-negative, so the signed figure is
a plain ``int`` (see qrza.core.money).
"""

import uuid
from dataclasses import dataclass

from qrza.core.money import Money


@dataclass(frozen=True, slots=True)
class Balance:
    """One person's net in a group: what is owed to them minus what they owe."""

    user_id: uuid.UUID
    currency: str
    net: int

    @property
    def amount(self) -> Money:
        """The size of the net, without its direction."""
        return Money(abs(self.net), self.currency)


@dataclass(frozen=True, slots=True)
class OpenDebt:
    id: uuid.UUID
    expense_id: uuid.UUID
    debtor: uuid.UUID
    creditor: uuid.UUID
    original: Money
    outstanding: Money
    status: str
