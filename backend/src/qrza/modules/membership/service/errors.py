"""Turn the database's known refusals into membership errors."""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy.exc import DBAPIError

from qrza.core.db import db_message, sqlstate
from qrza.modules.membership.domain.errors import (
    ForbiddenError,
    OpenBalancesError,
    PersonalWorkspaceError,
    WorkspaceArchivedError,
)

_INSUFFICIENT_PRIVILEGE = "42501"
_CHECK_VIOLATION = "23514"


@contextmanager
def translated() -> Iterator[None]:
    """Known refusals become domain errors; anything else is re-raised unchanged."""
    try:
        yield
    except DBAPIError as error:
        code, message = sqlstate(error), db_message(error) or ""
        if code == _INSUFFICIENT_PRIVILEGE:
            raise ForbiddenError from None
        if code == _CHECK_VIOLATION:
            if message.startswith("open_balances"):
                raise OpenBalancesError from None
            if "archived" in message:
                raise WorkspaceArchivedError from None
            if "personal workspace" in message:
                raise PersonalWorkspaceError from None
        raise
