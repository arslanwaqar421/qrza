"""Members and invitations as the API sees them."""

import uuid
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class Member:
    user_id: uuid.UUID
    display_name: str
    role: str
    status: str
    joined_at: datetime


@dataclass(frozen=True, slots=True)
class Invitation:
    id: uuid.UUID
    kind: str
    email: str | None
    role: str
    max_uses: int | None
    use_count: int
    status: str
    expires_at: datetime
    created_by: uuid.UUID
    created_at: datetime

    def effective_status(self, now: datetime) -> str:
        """'expired' for a pending invitation past its expiry; nothing stores that."""
        if self.status == "pending" and self.expires_at <= now:
            return "expired"
        return self.status


@dataclass(frozen=True, slots=True)
class NewInvitation:
    kind: str
    email: str | None
    role: str
    max_uses: int | None
    expires_in_days: int


@dataclass(frozen=True, slots=True)
class IssuedInvitation:
    """A new invitation and its token, which is shown once and never stored."""

    invitation: Invitation
    token: str
