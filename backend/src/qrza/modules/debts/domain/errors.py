"""Refusals of debt actions. Messages are fixed text, never database wording.
Clients branch on ``code``."""


class DebtError(Exception):
    status = 400
    code = "debt_error"
    message = "the debt could not be changed"

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.message)


class DebtNotFoundError(DebtError):
    """The debt does not exist, or the caller cannot see it."""

    status = 404
    code = "debt_not_found"
    message = "debt not found"


class WriteOffForbiddenError(DebtError):
    status = 403
    code = "forbidden"
    message = "only the workspace owner writes off debts"


class DebtNotOpenError(DebtError):
    status = 409
    code = "debt_not_open"
    message = "this debt is already settled or closed"


class PendingSettlementsError(DebtError):
    status = 409
    code = "pending_settlements_exist"
    message = "answer the pending payments on this debt first"


class GroupArchivedError(DebtError):
    status = 409
    code = "group_archived"
    message = "the group is archived"
