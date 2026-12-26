"""Refusals of settlement actions. Messages are fixed text, never database
wording or other people's details. Clients branch on ``code``."""


class SettlementError(Exception):
    status = 400
    code = "settlement_error"
    message = "the settlement could not be saved"

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.message)


class SettlementNotFoundError(SettlementError):
    """The settlement does not exist, or the caller cannot see it."""

    status = 404
    code = "settlement_not_found"
    message = "settlement not found"


class DebtNotFoundError(SettlementError):
    status = 404
    code = "debt_not_found"
    message = "debt not found"


class InvalidSettlementError(SettlementError):
    status = 422
    code = "invalid_settlement"
    message = "the settlement is not valid"


class ExceedsOutstandingError(SettlementError):
    status = 422
    code = "settlement_exceeds_outstanding"
    message = "that is more than is still owed on this debt"


class ExceedsOutstandingOnConfirmError(ExceedsOutstandingError):
    """The debt went down after the payment was recorded; reject it and re-record."""

    status = 409


class DebtNotOpenError(SettlementError):
    status = 409
    code = "debt_not_open"
    message = "this debt is already settled or closed"


class UserDeactivatedError(SettlementError):
    """The other person's account is being deleted (migration 0055)."""

    status = 409
    code = "user_deactivated"
    message = "a person on this payment has a deactivated account"


class GroupArchivedError(SettlementError):
    status = 409
    code = "group_archived"
    message = "the group is archived"


class NotPendingError(SettlementError):
    status = 409
    code = "settlement_not_pending"
    message = "the settlement is no longer pending"


class NotRecipientError(SettlementError):
    status = 403
    code = "not_settlement_recipient"
    message = "only the person receiving the money can do this"


class NotRecorderError(SettlementError):
    status = 403
    code = "not_settlement_payer"
    message = "only the person who recorded the payment can cancel it"


class SettlementForbiddenError(SettlementError):
    status = 403
    code = "forbidden"
    message = "you cannot record payments here"


class IdempotencyKeyReusedError(SettlementError):
    status = 409
    code = "idempotency_key_reused"
    message = "this Idempotency-Key was already used for a different payment"
