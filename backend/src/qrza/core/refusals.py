"""What a request leaves behind for the record of refused access (SAD 5.3).

The parts of the app that know something about a refusal note it on the
request: the workspace dependencies who the caller is, the error handler the
problem code, and a few routes what the answer does not show. The audit module's
middleware reads it once the response has gone out. It lives here so that those
who note need not import that module.
"""

import uuid
from dataclasses import dataclass

from starlette.requests import Request
from starlette.types import Scope

_KEY = "qrza_refusal"


@dataclass(slots=True)
class Refusal:
    #: The caller and workspace, set only for an active member or guest of it.
    user_id: uuid.UUID | None = None
    workspace_id: uuid.UUID | None = None
    #: The answer, when it is a problem response.
    status: int | None = None
    code: str | None = None
    #: A refusal answered as 404, so that it does not show.
    hidden: bool = False
    #: Oversight was asked for in the body; the query string shows it by itself.
    oversight: bool = False


def _noted(scope: Scope) -> Refusal:
    state = scope.setdefault("state", {})
    noted = state.get(_KEY)
    if not isinstance(noted, Refusal):
        noted = state[_KEY] = Refusal()
    return noted


def refusal(scope: Scope) -> Refusal | None:
    """What was noted during this request, if anything."""
    noted = scope.get("state", {}).get(_KEY)
    return noted if isinstance(noted, Refusal) else None


def note_caller(request: Request, user_id: uuid.UUID, workspace_id: uuid.UUID) -> None:
    noted = _noted(request.scope)
    noted.user_id, noted.workspace_id = user_id, workspace_id


def note_problem(request: Request, status: int, code: str) -> None:
    noted = _noted(request.scope)
    noted.status, noted.code = status, code


def note_hidden_refusal(request: Request) -> None:
    _noted(request.scope).hidden = True


def note_oversight(request: Request) -> None:
    _noted(request.scope).oversight = True
