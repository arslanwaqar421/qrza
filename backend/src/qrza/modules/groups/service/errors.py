"""Turn the database's known refusals into group errors."""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy.exc import DBAPIError

from qrza.core.db import db_constraint, db_message, sqlstate
from qrza.modules.groups.domain.errors import (
    AlreadyParticipantError,
    AlreadyWorkspaceMemberError,
    CategoryExistsError,
    GroupArchivedError,
    GroupForbiddenError,
    GroupsError,
    InvitationAlreadyPendingError,
    LastManagerError,
    OpenBalancesError,
    PersonalWorkspaceRestrictedError,
    WorkspaceArchivedError,
)

_INSUFFICIENT_PRIVILEGE = "42501"
_CHECK_VIOLATION = "23514"
_UNIQUE_VIOLATION = "23505"

_CATEGORY_NAME = "uq_categories_active_name"
_PARTICIPANT_KEY = "group_participants_pkey"
_PENDING_INVITATION = "uq_group_invitations_pending"


# Guard messages that start with a stable code, and the error each one is.
_CHECK_CODES: dict[str, type[GroupsError]] = {
    "open_balances": OpenBalancesError,
    "last_manager": LastManagerError,
    "personal_workspace_restricted": PersonalWorkspaceRestrictedError,
    "already_workspace_member": AlreadyWorkspaceMemberError,
}
_CHECK_PHRASES: dict[str, type[GroupsError]] = {
    "workspace is archived": WorkspaceArchivedError,
    "group is archived": GroupArchivedError,
}
_UNIQUE: dict[str, type[GroupsError]] = {
    _CATEGORY_NAME: CategoryExistsError,
    _PARTICIPANT_KEY: AlreadyParticipantError,
    _PENDING_INVITATION: InvitationAlreadyPendingError,
}


def _known(error: DBAPIError) -> type[GroupsError] | None:
    code, message = sqlstate(error), db_message(error) or ""
    if code == _INSUFFICIENT_PRIVILEGE:
        return GroupForbiddenError
    if code == _CHECK_VIOLATION:
        for prefix, known in _CHECK_CODES.items():
            if message.startswith(prefix):
                return known
        for phrase, known in _CHECK_PHRASES.items():
            if phrase in message:
                return known
    if code == _UNIQUE_VIOLATION:
        return _UNIQUE.get(db_constraint(error) or "")
    return None


@contextmanager
def translated() -> Iterator[None]:
    """Known refusals become domain errors; anything else is re-raised unchanged."""
    try:
        yield
    except DBAPIError as error:
        known = _known(error)
        if known is None:
            raise
        raise known from None
