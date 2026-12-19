"""Refusals of payment account actions. Clients branch on ``code``; messages never
repeat a number or IBAN."""


class PaymentAccountError(Exception):
    status = 400
    code = "payment_account_error"
    message = "the payment account could not be handled"

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.message)


class PaymentAccountNotFoundError(PaymentAccountError):
    """The account does not exist, is not the caller's, or they may not see it."""

    status = 404
    code = "payment_account_not_found"
    message = "payment account not found"


class PaymentAccountsHiddenError(PaymentAccountError):
    """The caller neither owes this person nor has a payment to them waiting
    (or the person is unknown): the same answer either way."""

    status = 404
    code = "not_found"
    message = "not found"


class InvalidProviderError(PaymentAccountError):
    status = 422
    code = "invalid_provider"
    message = "choose an active bank or wallet"


class InvalidIbanError(PaymentAccountError):
    status = 422
    code = "invalid_iban"
    message = "enter a valid Pakistani IBAN for the chosen bank (PK, 24 characters)"


class InvalidAccountNumberError(PaymentAccountError):
    status = 422
    code = "invalid_account_number"
    message = "enter a valid account number for the chosen bank or wallet"


class DuplicatePaymentAccountError(PaymentAccountError):
    status = 409
    code = "duplicate_payment_account"
    message = "you already have this account"


class PaymentAccountLimitError(PaymentAccountError):
    status = 409
    code = "payment_account_limit"
    message = "you have reached the limit of active payment accounts"


class PaymentAccountDeactivatedError(PaymentAccountError):
    status = 409
    code = "payment_account_deactivated"
    message = "this payment account is deactivated"


class VersionConflictError(PaymentAccountError):
    status = 412
    code = "version_conflict"
    message = "the payment account changed since you read it"


class ReauthenticationRequiredError(PaymentAccountError):
    status = 403
    code = "reauthentication_required"
    message = "sign in again to see the full number"


class PaymentAccountForbiddenError(PaymentAccountError):
    status = 403
    code = "forbidden"
    message = "viewers cannot see other people's payment accounts"


class PaymentAccountUnavailableError(PaymentAccountError):
    """The stored number cannot be decrypted with the configured key (a changed
    QRZA_PAYMENT_ACCOUNT_KEY or key id); nothing about the value is shown."""

    status = 503
    code = "payment_account_unavailable"
    message = "this payment account cannot be shown right now"
