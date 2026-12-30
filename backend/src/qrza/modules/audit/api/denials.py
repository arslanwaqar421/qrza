"""Records a refused action once its response has gone out, so the answer is the
same whether or not the record can be written."""

from http import HTTPStatus
from urllib.parse import parse_qsl

from starlette.types import ASGIApp, Receive, Scope, Send

from qrza.core.logging import get_logger
from qrza.core.refusals import Refusal, refusal
from qrza.modules.audit.domain.model import DeniedKind
from qrza.modules.audit.service.denials import record_access_denied

DENIED_CODES = ("forbidden", "oversight_disabled")
# The routes on another person's payment accounts.
_THEIR_ACCOUNTS = "/users/{user_id}/payment-accounts"
# The spellings of a true query value that the routes accept.
_TRUE = frozenset({"1", "true", "t", "yes", "y", "on"})

log = get_logger(__name__)


def _asked_for_oversight(scope: Scope) -> bool:
    query = parse_qsl(scope.get("query_string", b"").decode("latin-1"))
    values = [value for name, value in query if name == "oversight"]
    return bool(values) and values[-1].lower() in _TRUE  # the last one is what routes read


def _refused(noted: Refusal) -> bool:
    return noted.hidden or (noted.status == HTTPStatus.FORBIDDEN and noted.code in DENIED_CODES)


def _kind(scope: Scope, noted: Refusal, route: str) -> DeniedKind:
    if _THEIR_ACCOUNTS in route:
        return "payment_account"
    if noted.code == "oversight_disabled" or noted.oversight or _asked_for_oversight(scope):
        return "oversight"
    return "role"


class AccessDeniedMiddleware:
    """Writes ``security.access_denied`` for a refused member or guest."""

    def __init__(self, app: ASGIApp, *, path_prefix: str) -> None:
        self.app = app
        self.path_prefix = path_prefix

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self.app(scope, receive, send)
        if scope["type"] != "http":
            return
        noted = refusal(scope)
        if noted is None or noted.user_id is None or noted.workspace_id is None:
            return
        if noted.code is None or not _refused(noted):
            return
        # The template, never the path: it holds no ids.
        route = str(getattr(scope.get("route"), "path", "")).removeprefix(self.path_prefix)
        state = scope["app"].state
        try:
            await record_access_denied(
                state.session_factory,
                state.redis,
                user_id=noted.user_id,
                workspace_id=noted.workspace_id,
                kind=_kind(scope, noted, route),
                method=scope["method"],
                route=route,
                code=noted.code,
            )
        except Exception as error:
            # The type only: a database error's message can hold personal data.
            log.warning("access_denied_not_recorded", error_type=type(error).__name__)
