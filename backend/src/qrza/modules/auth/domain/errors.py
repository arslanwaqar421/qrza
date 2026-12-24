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


class WrongCurrentPasswordError(AuthError):
    """The current password given to change it is wrong, or the account has none."""


class InvalidIdTokenError(AuthError):
    """A provider sign-in that cannot be trusted: a bad signature, audience, issuer
    or expiry, a nonce or state that is unknown, used or does not match, or a code
    the provider refused. One fixed response, whatever the cause."""


class SignInProviderUnavailableError(AuthError):
    """The provider (its keys or token endpoint) or the store of nonces and states
    could not be reached; the caller should retry shortly."""


class ProviderEmailNotVerifiedError(AuthError):
    """A new account from a provider whose email is missing or not verified there."""


class SessionNotFoundError(AuthError):
    """No live session of the caller has this id: unknown, someone else's, revoked
    or expired, all the same."""


class AccountExistsLinkRequiredError(AuthError):
    """The provider's verified email already has an account: never merged silently.
    The user signs in to it and links the provider from settings."""


class ReauthenticationRequiredError(AuthError):
    """Linking or unlinking a provider without a sign-in on this session in the
    last five minutes."""


class IdentityAlreadyLinkedError(AuthError):
    """The provider subject already has an active link, to this user or another."""


class ProviderAlreadyLinkedError(AuthError):
    """The user already has an active identity at this provider, with another subject."""


class IdentityNotFoundError(AuthError):
    """The user has no active identity at this provider."""


class LastSignInMethodError(AuthError):
    """Unlinking would leave the user with no password and no other identity."""
