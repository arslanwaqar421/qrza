"""Public interface of the expenses module.

Other modules may import only from this file, never from expenses.api, .service,
.domain or .repo. ``router`` serves the expense endpoints under
/api/v1/workspaces/{workspace_id}.
"""

from qrza.modules.expenses.api.routes import router
from qrza.modules.expenses.domain.drafts import EditKind, ExpenseDraft
from qrza.modules.expenses.domain.errors import (
    ExpenseError,
    ExpenseNotFoundError,
    ExpensePermissionError,
    ExpenseReversedError,
    GroupArchivedError,
    InvalidExpenseError,
    RevisionConflictError,
    SettlementsExistError,
)
from qrza.modules.expenses.domain.splits import Participant, SplitMethod
from qrza.modules.expenses.service.posting import edit_expense, post_expense, reverse_expense

__all__ = [
    "EditKind",
    "ExpenseDraft",
    "ExpenseError",
    "ExpenseNotFoundError",
    "ExpensePermissionError",
    "ExpenseReversedError",
    "GroupArchivedError",
    "InvalidExpenseError",
    "Participant",
    "RevisionConflictError",
    "SettlementsExistError",
    "SplitMethod",
    "edit_expense",
    "post_expense",
    "reverse_expense",
    "router",
]
