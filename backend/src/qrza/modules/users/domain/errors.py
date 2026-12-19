"""Refusals of the users module."""


class ProfileError(Exception):
    """Base class for refusals of a change to the caller's own profile."""


class PhoneUnavailableError(ProfileError):
    """The phone number cannot be set (another account already has it)."""


class WorkspaceNotFoundError(ProfileError):
    """No such workspace among the caller's own (absent or not theirs, alike)."""
