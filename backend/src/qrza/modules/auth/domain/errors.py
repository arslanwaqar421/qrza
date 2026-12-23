"""What can go wrong when signing up, signing in or presenting a token.

Each error maps to one fixed response; none says which check failed, so a caller
cannot tell an unknown email from a wrong password, or a revoked token from an
expired one.
"""


class AuthError(Exception):
    """Base class for the auth module's refusals."""


class EmailTakenError(AuthError):
    """Sign-up with an email that already has an account."""


class InvalidCredentialsError(AuthError):
    """Unknown email, wrong password, no password, or an account that cannot sign in."""


class InvalidRefreshTokenError(AuthError):
    """Unknown, expired, revoked or already rotated refresh token."""


class NotAuthenticatedError(AuthError):
    """Missing or invalid access token, or its session or token version is no longer valid."""


class PasswordHashingBusyError(AuthError):
    """No password-hashing slot came free in time; the caller should retry shortly."""


class InvalidSingleUseTokenError(AuthError):
    """Unknown, expired or already used email verification or password reset token."""


class BreachedPasswordError(AuthError):
    """A new password that appears in known data breaches (API spec 2.4)."""


class WrongCurrentPasswordError(AuthError):
    """The current password given to change it is wrong, or the account has none."""
