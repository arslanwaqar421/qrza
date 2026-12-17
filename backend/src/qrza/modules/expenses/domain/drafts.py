"""What a caller asks to post: one expense, or the next revision of one."""

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from qrza.core.money import Money
from qrza.modules.expenses.domain.splits import Participant, SplitMethod

TITLE_MAX = 120
DESCRIPTION_MAX = 1000
REASON_MAX = 500


class EditKind(StrEnum):
    """A revision that keeps the expense: a plain edit, or a correction with a reason."""

    EDIT = "edit"
    CORRECTION = "correction"


@dataclass(frozen=True, slots=True)
class ExpenseDraft:
    """An expense as entered: who paid what, and how the amount is shared.

    ``participants`` are the inputs of ``calculate_shares`` for ``split_method``.
    """

    title: str
    amount: Money
    category_id: uuid.UUID
    expense_date: date
    split_method: SplitMethod
    payers: Mapping[uuid.UUID, Money]
    participants: Sequence[Participant]
    description: str | None = None
