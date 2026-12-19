"""Values the users module works with."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ProfileChanges:
    """What PATCH /me changes; a field is changed only when named in ``given``."""

    given: frozenset[str]
    display_name: str | None = None
    phone_e164: str | None = None
    locale: str | None = None
