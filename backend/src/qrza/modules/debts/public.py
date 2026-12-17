"""Public interface of the debts module.

Other modules may import only from this file, never from debts.api, .service,
.domain or .repo.
"""

from qrza.modules.debts.domain.allocation import AllocationError, Debt, allocate_debts
from qrza.modules.debts.domain.balances import Balance, OpenDebt
from qrza.modules.debts.service.balances import balance_between, group_balances, user_debts

__all__ = [
    "AllocationError",
    "Balance",
    "Debt",
    "OpenDebt",
    "allocate_debts",
    "balance_between",
    "group_balances",
    "user_debts",
]
