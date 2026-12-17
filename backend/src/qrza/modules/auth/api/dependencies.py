"""Request dependencies: the authenticated caller and what the use cases need."""

from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.errors import ApiError
from qrza.core.signing_keys import SigningKeys
from qrza.modules.auth.domain.errors import NotAuthenticatedError
from qrza.modules.auth.domain.model import AuthenticatedUser
from qrza.modules.auth.service import accounts


def session_factory(request: Request) -> async_sessionmaker[AsyncSession]:
    factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    return factory


def signing_keys(request: Request) -> SigningKeys:
    keys: SigningKeys = request.app.state.signing_keys
    return keys


def client_info(request: Request) -> accounts.ClientInfo:
    host = request.client.host if request.client else None
    return accounts.ClientInfo.from_request(host, request.headers.get("user-agent"))


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def unauthenticated(*, token_given: bool) -> ApiError:
    challenge = 'Bearer error="invalid_token"' if token_given else "Bearer"
    return ApiError(
        401,
        "unauthenticated",
        "Authentication required.",
        headers={"WWW-Authenticate": challenge},
    )


async def require_user(request: Request) -> AuthenticatedUser:
    """The caller proven by ``Authorization: Bearer <access token>``, or 401.

    Checks the token's signature and claims, then that the user is active, the
    token's version is the user's current one and its session is not revoked.
    """
    header = request.headers.get("authorization")
    if not header:
        raise unauthenticated(token_given=False)
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise unauthenticated(token_given=False)
    try:
        return await accounts.authenticate(
            session_factory(request), signing_keys(request), token.strip()
        )
    except NotAuthenticatedError:
        raise unauthenticated(token_given=True) from None


CurrentUser = Annotated[AuthenticatedUser, Depends(require_user)]
