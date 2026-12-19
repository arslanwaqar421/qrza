"""Public interface of the expenses module.

Other modules may import only from this file, never from expenses.api, .service,
.domain or .repo. ``router`` serves the expense endpoints under
/api/v1/workspaces/{workspace_id}.

For recurring expenses: ``ExpenseFields`` is the create-expense body without
its date, ``expense_draft`` turns it into a dated draft, ``validate_expense``
refuses a draft as creating it would (without posting), ``create_expense``
posts it as the scope's user with every check the API makes, and
``api_error`` gives the API's answer to an expense or group refusal.
"""

from qrza.modules.expenses.api.routes import api_error, expense_draft, router
from qrza.modules.expenses.api.schemas import ExpenseFields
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
from qrza.modules.expenses.service.expenses import create_expense, validate_expense
from qrza.modules.expenses.service.posting import edit_expense, post_expense, reverse_expense

__all__ = [
    "EditKind",
    "ExpenseDraft",
    "ExpenseError",
    "ExpenseFields",
    "ExpenseNotFoundError",
    "ExpensePermissionError",
    "ExpenseReversedError",
    "GroupArchivedError",
    "InvalidExpenseError",
    "Participant",
    "RevisionConflictError",
    "SettlementsExistError",
    "SplitMethod",
    "api_error",
    "create_expense",
    "edit_expense",
    "expense_draft",
    "post_expense",
    "reverse_expense",
    "router",
    "validate_expense",
]
