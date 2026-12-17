"""Values the auth module hands out."""

import uuid
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class AuthenticatedUser:
    """The caller of a request, proven by a valid access token and a live session."""

    user_id: uuid.UUID
    session_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class AccountSummary:
    """What the client learns about the account it just signed in to."""

    id: uuid.UUID
    email: str | None
    display_name: str
    email_verified_at: datetime | None
    last_active_workspace_id: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class TokenPair:
    access_token: str
    access_expires_in: int
    refresh_token: str
    refresh_expires_at: datetime


@dataclass(frozen=True, slots=True)
class SignedIn:
    tokens: TokenPair
    account: AccountSummary
