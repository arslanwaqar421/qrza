"""Errors of expense posting. Messages are fixed text: they never carry amounts,
other people's details or database wording, so they are safe to show the caller.
Clients branch on ``code``."""


class ExpenseError(Exception):
    code = "expense_error"
    message = "the expense could not be saved"

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.message)


class InvalidExpenseError(ExpenseError):
    code = "invalid_expense"
    message = "the expense is not valid"


class ExpenseNotFoundError(ExpenseError):
    """The expense or group does not exist, or the caller cannot see it."""

    code = "not_found"
    message = "not found"


class ExpensePermissionError(ExpenseError):
    code = "forbidden"
    message = "you cannot change expenses here"


class RevisionConflictError(ExpenseError):
    """The expense moved on since the caller read it."""

    code = "conflict"
    message = "the expense was changed by someone else; reload it and try again"


class SettlementsExistError(ExpenseError):
    code = "settlements_exist"
    message = "money has already moved against this expense, so it cannot be changed"


class UserDeactivatedError(ExpenseError):
    """A new payer or participant whose account is deactivated."""

    code = "user_deactivated"
    message = "a person on this expense has a deactivated account"


class GroupArchivedError(ExpenseError):
    code = "group_archived"
    message = "the group is archived"


class ExpenseReversedError(ExpenseError):
    code = "expense_reversed"
    message = "a reversed expense cannot change"


class IdempotencyKeyReusedError(ExpenseError):
    """The caller's Idempotency-Key already created a different expense."""

    code = "idempotency_key_reused"
    message = "this Idempotency-Key was already used for a different expense"
