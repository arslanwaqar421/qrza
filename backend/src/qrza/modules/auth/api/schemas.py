"""Request and response bodies for /api/v1/auth."""

import re
import unicodedata
import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic_core import PydanticCustomError

from qrza.modules.auth.service.passwords import (
    PASSWORD_MAX_LENGTH,
    PASSWORD_MIN_LENGTH,
    normalise_password,
)

EMAIL_MAX_LENGTH = 254
DISPLAY_NAME_MAX_LENGTH = 60
REFRESH_TOKEN_MAX_LENGTH = 128
# Email verification and password reset tokens are 43 base64url characters; the
# bounds leave room to change that without letting anything else through.
SINGLE_USE_TOKEN_MIN_LENGTH = 20
SINGLE_USE_TOKEN_MAX_LENGTH = 128
SINGLE_USE_TOKEN_PATTERN = r"^[A-Za-z0-9_-]+$"  # noqa: S105 - a format, not a secret
# Nonces and states this server issues are 43 base64url characters, like the
# single-use tokens.
OAUTH_VALUE_MIN_LENGTH = SINGLE_USE_TOKEN_MIN_LENGTH
OAUTH_VALUE_MAX_LENGTH = SINGLE_USE_TOKEN_MAX_LENGTH
# Google's ID tokens are one to two kilobytes.
ID_TOKEN_MAX_LENGTH = 4096
AUTHORIZATION_CODE_MAX_LENGTH = 2048
# NFKC can expand one character up to 18 times (U+FDFA), so input longer than
# this is refused before it is normalised: the length rules run only afterwards.
PASSWORD_RAW_MAX_LENGTH = 4 * PASSWORD_MAX_LENGTH

# Deliberately plain: one @, no spaces or control characters, a dotted domain.
_EMAIL = re.compile(
    r"^[^@\s\x00-\x1f\x7f]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+$"
)


# Characters the mailer refuses in an address (core.mail.plain_address): accepting
# them would make an account no mail can reach, or a To header naming someone else.
_UNMAILABLE = frozenset(',;<>"() ')


def _mailable_email(value: str) -> str:
    """Refuse an address the mailer would refuse, and any non-ASCII character
    (a local part outside ASCII needs SMTPUTF8, which the mailer does not use)."""
    if not value.isascii() or any(ch in _UNMAILABLE for ch in value):
        raise ValueError("must be a valid email address")
    return value


def normalise_email(value: object) -> object:
    return value.strip().lower() if isinstance(value, str) else value


def _normalise_password(value: object) -> object:
    # Before the length rules, so they count the password as it is hashed.
    if not isinstance(value, str):
        return value
    if len(value) > PASSWORD_RAW_MAX_LENGTH:
        # The same error the max_length rule gives, without normalising a huge input.
        raise PydanticCustomError(
            "string_too_long",
            "String should have at most {max_length} characters",
            {"max_length": PASSWORD_MAX_LENGTH},
        )
    return normalise_password(value)


def _no_control_characters(value: str) -> str:
    # Control, format and surrogate characters (Unicode category C): no account
    # has them, and the database cannot even store some (NUL, lone surrogates).
    if any(unicodedata.category(ch).startswith("C") for ch in value):
        raise ValueError("must not contain control characters")
    return value


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)


class RegisterRequest(_Body):
    email: str = Field(max_length=EMAIL_MAX_LENGTH)
    password: str = Field(min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH)
    display_name: str = Field(min_length=1, max_length=DISPLAY_NAME_MAX_LENGTH)

    _normalise_email = field_validator("email", mode="before")(normalise_email)
    _normalise_password = field_validator("password", mode="before")(_normalise_password)

    @field_validator("email")
    @classmethod
    def _valid_email(cls, value: str) -> str:
        if not _EMAIL.match(value):
            raise ValueError("must be a valid email address")
        return _mailable_email(_no_control_characters(value))

    @field_validator("display_name", mode="before")
    @classmethod
    def _strip_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("display_name")
    @classmethod
    def _printable_name(cls, value: str) -> str:
        return _no_control_characters(value)


class LoginRequest(_Body):
    email: str = Field(min_length=1, max_length=EMAIL_MAX_LENGTH)
    password: str = Field(min_length=1, max_length=PASSWORD_MAX_LENGTH)

    _normalise_email = field_validator("email", mode="before")(normalise_email)
    _normalise_password = field_validator("password", mode="before")(_normalise_password)
    _printable_email = field_validator("email")(_no_control_characters)


class RefreshRequest(_Body):
    refresh_token: str = Field(min_length=1, max_length=REFRESH_TOKEN_MAX_LENGTH)


class VerifyEmailRequest(_Body):
    token: str = Field(
        min_length=SINGLE_USE_TOKEN_MIN_LENGTH,
        max_length=SINGLE_USE_TOKEN_MAX_LENGTH,
        pattern=SINGLE_USE_TOKEN_PATTERN,
    )


class ForgotPasswordRequest(_Body):
    email: str = Field(min_length=1, max_length=EMAIL_MAX_LENGTH)

    _normalise_email = field_validator("email", mode="before")(normalise_email)

    @field_validator("email")
    @classmethod
    def _mailable(cls, value: str) -> str:
        return _mailable_email(_no_control_characters(value))


class _TicketRequest(_Body):
    ticket: str = Field(
        min_length=SINGLE_USE_TOKEN_MIN_LENGTH,
        max_length=SINGLE_USE_TOKEN_MAX_LENGTH,
        pattern=SINGLE_USE_TOKEN_PATTERN,
    )


class ReactivateRequest(_TicketRequest):
    pass


class CancelDeletionRequest(_TicketRequest):
    pass


class ResetPasswordRequest(_Body):
    token: str = Field(
        min_length=SINGLE_USE_TOKEN_MIN_LENGTH,
        max_length=SINGLE_USE_TOKEN_MAX_LENGTH,
        pattern=SINGLE_USE_TOKEN_PATTERN,
    )
    # The same rules as at sign-up.
    new_password: str = Field(min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH)

    _normalise_password = field_validator("new_password", mode="before")(_normalise_password)


class ChangePasswordRequest(_Body):
    current_password: str = Field(min_length=1, max_length=PASSWORD_MAX_LENGTH)
    new_password: str = Field(min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH)

    _normalise_password = field_validator("current_password", "new_password", mode="before")(
        _normalise_password
    )


class OAuthSignInRequest(_Body):
    id_token: str = Field(min_length=1, max_length=ID_TOKEN_MAX_LENGTH)
    nonce: str = Field(
        min_length=OAUTH_VALUE_MIN_LENGTH,
        max_length=OAUTH_VALUE_MAX_LENGTH,
        pattern=SINGLE_USE_TOKEN_PATTERN,
    )


class LinkIdentityRequest(OAuthSignInRequest):
    provider: str = Field(min_length=1, max_length=32)


class IdentityResponse(BaseModel):
    provider: str
    provider_email: str | None
    linked_at: datetime


class IdentityListResponse(BaseModel):
    items: list[IdentityResponse]
    has_password: bool


class AuthorizationUrlResponse(BaseModel):
    authorization_url: str


class FinishWebLinkRequest(_Body):
    code: str = Field(min_length=1, max_length=AUTHORIZATION_CODE_MAX_LENGTH)
    state: str = Field(
        min_length=OAUTH_VALUE_MIN_LENGTH,
        max_length=OAUTH_VALUE_MAX_LENGTH,
        pattern=SINGLE_USE_TOKEN_PATTERN,
    )


class OAuthNonceResponse(BaseModel):
    nonce: str
    expires_at: datetime


class TokenResponse(BaseModel):
    token_type: Literal["Bearer"] = "Bearer"  # noqa: S105 - OAuth token type, not a secret
    access_token: str
    expires_in: int
    refresh_token: str
    refresh_expires_at: datetime


class AccountResponse(BaseModel):
    id: uuid.UUID
    email: str | None
    display_name: str
    email_verified_at: datetime | None
    last_active_workspace_id: uuid.UUID | None


class SessionResponse(BaseModel):
    id: uuid.UUID
    device_name: str | None
    platform: str | None
    user_agent: str | None
    ip_address: str | None
    # Roughly where that address is (English names), null when unknown.
    city: str | None
    country: str | None
    created_at: datetime
    last_used_at: datetime
    current: bool


class SessionListResponse(BaseModel):
    items: list[SessionResponse]


class SignInResponse(TokenResponse):
    user: AccountResponse
