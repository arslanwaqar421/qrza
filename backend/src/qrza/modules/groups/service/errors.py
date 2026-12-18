"""Turn the database's known refusals into group errors."""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy.exc import DBAPIError

from qrza.core.db import db_constraint, db_message, sqlstate
from qrza.modules.groups.domain.errors import (
    AlreadyParticipantError,
    CategoryExistsError,
    GroupArchivedError,
    GroupForbiddenError,
    LastManagerError,
    OpenBalancesError,
    WorkspaceArchivedError,
)

_INSUFFICIENT_PRIVILEGE = "42501"
_CHECK_VIOLATION = "23514"
_UNIQUE_VIOLATION = "23505"

_CATEGORY_NAME = "uq_categories_active_name"
_PARTICIPANT_KEY = "group_participants_pkey"


@contextmanager
def translated() -> Iterator[None]:
    """Known refusals become domain errors; anything else is re-raised unchanged."""
    try:
        yield
    except DBAPIError as error:
        code, message = sqlstate(error), db_message(error) or ""
        if code == _INSUFFICIENT_PRIVILEGE:
            raise GroupForbiddenError from None
        if code == _CHECK_VIOLATION:
            if message.startswith("open_balances"):
                raise OpenBalancesError from None
            if message.startswith("last_manager"):
                raise LastManagerError from None
            if "workspace is archived" in message:
                raise WorkspaceArchivedError from None
            if "group is archived" in message:
                raise GroupArchivedError from None
        if code == _UNIQUE_VIOLATION:
            constraint = db_constraint(error)
            if constraint == _CATEGORY_NAME:
                raise CategoryExistsError from None
            if constraint == _PARTICIPANT_KEY:
                raise AlreadyParticipantError from None
        raise
