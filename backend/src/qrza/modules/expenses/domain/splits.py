"""How an expense amount is divided among the people who share it.

Equal, percentage and shares splits are proportional: each person's exact share
is ``amount * weight / total_weight`` in minor units. Rounding is largest
remainder: everyone gets the floor of their exact share, then the minor units
left over go one each to the largest fractional remainders, ties broken by the
order the participants were given in. So every share is within one minor unit
of its exact proportion and the shares add up to the amount exactly.

Inputs follow the database columns: percentages ``numeric(7, 4)`` adding up to
exactly 100, shares ``numeric(12, 4)`` above zero, exact amounts in the expense
currency adding up to the amount. A split has at most ``MAX_EXPENSE_PEOPLE``
participants.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from qrza.core.money import (
    MAX_EXPENSE_PEOPLE,
    CurrencyMismatchError,
    Money,
    MoneyError,
    scaled_integer,
)

INPUT_SCALE = 4  # decimals of input_percent and input_shares
_PERCENT_TOTAL = Decimal(100)
_SHARES_MAX = Decimal("99999999.9999")  # numeric(12, 4)


class SplitMethod(StrEnum):
    EQUAL = "equal"
    EXACT = "exact"
    PERCENTAGE = "percentage"
    SHARES = "shares"


class SplitError(ValueError):
    """The split inputs cannot produce a valid set of shares."""


class ZeroAmountError(SplitError):
    pass


class NoParticipantsError(SplitError):
    pass


class TooManyParticipantsError(SplitError):
    pass


class DuplicateParticipantError(SplitError):
    pass


class SplitInputMismatchError(SplitError):
    """A participant's input does not match the split method."""


class ExactTotalError(SplitError):
    pass


class PercentTotalError(SplitError):
    pass


class InvalidWeightError(SplitError):
    """A percentage or share count that is not positive or too precise to store."""


@dataclass(frozen=True, slots=True)
class Participant:
    """One person in a split; set only the input that the method uses."""

    user_id: uuid.UUID
    exact: Money | None = None
    percent: Decimal | None = None
    shares: Decimal | None = None


@dataclass(frozen=True, slots=True)
class Share:
    user_id: uuid.UUID
    amount: Money


def calculate_shares(
    amount: Money, method: SplitMethod, participants: Sequence[Participant]
) -> list[Share]:
    """Each participant's share of ``amount``, in the order given."""
    if amount.is_zero():
        raise ZeroAmountError("an expense amount must be above zero")
    if not participants:
        raise NoParticipantsError("a split needs at least one participant")
    if len(participants) > MAX_EXPENSE_PEOPLE:
        raise TooManyParticipantsError(f"a split has at most {MAX_EXPENSE_PEOPLE} participants")
    if len({p.user_id for p in participants}) != len(participants):
        raise DuplicateParticipantError("a person can appear only once in a split")
    _check_inputs(method, participants)

    if method is SplitMethod.EXACT:
        return _exact(amount, participants)
    if method is SplitMethod.EQUAL:
        weights = [1] * len(participants)
    elif method is SplitMethod.PERCENTAGE:
        weights = [_weight(p.percent, _PERCENT_TOTAL, "percentage") for p in participants]
        if sum(weights) != _PERCENT_TOTAL.scaleb(INPUT_SCALE):
            raise PercentTotalError("percentages must add up to exactly 100")
    else:
        weights = [_weight(p.shares, _SHARES_MAX, "shares") for p in participants]
    units = largest_remainder(amount.minor_units, weights)
    return [
        Share(p.user_id, Money(u, amount.currency))
        for p, u in zip(participants, units, strict=True)
    ]


def largest_remainder(total: int, weights: Sequence[int]) -> list[int]:
    """Split ``total`` units in proportion to positive ``weights``; ties go to the earlier one."""
    weight_sum = sum(weights)
    floors = [total * w // weight_sum for w in weights]
    remainders = [total * w % weight_sum for w in weights]
    leftover = total - sum(floors)
    order = sorted(range(len(weights)), key=lambda i: (-remainders[i], i))
    for i in order[:leftover]:
        floors[i] += 1
    return floors


def _check_inputs(method: SplitMethod, participants: Sequence[Participant]) -> None:
    for p in participants:
        given = (p.exact is not None, p.percent is not None, p.shares is not None)
        wanted = (
            method is SplitMethod.EXACT,
            method is SplitMethod.PERCENTAGE,
            method is SplitMethod.SHARES,
        )
        if given != wanted:
            raise SplitInputMismatchError(f"each participant needs only the {method} input")


def _exact(amount: Money, participants: Sequence[Participant]) -> list[Share]:
    shares: list[Share] = []
    for p in participants:
        if p.exact is None:  # ruled out by _check_inputs; narrows the type
            raise SplitInputMismatchError("each participant needs only the exact input")
        if p.exact.currency != amount.currency:
            raise CurrencyMismatchError("exact amounts must be in the expense currency")
        shares.append(Share(p.user_id, p.exact))
    if sum(s.amount.minor_units for s in shares) != amount.minor_units:
        raise ExactTotalError("exact amounts must add up to the expense amount")
    return shares


def _weight(value: Decimal | None, maximum: Decimal, label: str) -> int:
    """``value`` as an integer count of 1/10**INPUT_SCALE, checked against the column."""
    if not isinstance(value, Decimal) or not value.is_finite():
        raise InvalidWeightError(f"each {label} value must be a finite decimal")
    if value <= 0:
        raise InvalidWeightError(f"each {label} value must be above zero")
    if value > maximum:
        raise InvalidWeightError(f"a {label} value is too large")
    try:
        scaled = scaled_integer(value, INPUT_SCALE)
    except MoneyError as exc:
        raise InvalidWeightError(f"a {label} value has too many digits or decimals") from exc
    if scaled is None:
        raise InvalidWeightError(f"a {label} value has more than {INPUT_SCALE} decimal places")
    return scaled
