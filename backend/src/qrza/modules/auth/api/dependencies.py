"""Request dependencies: the authenticated caller and what the use cases need.

All of them are ``async def``: FastAPI runs a plain ``def`` dependency in the
thread pool, which password hashing also uses, so a sync one would queue behind
a burst of sign-ins.
"""

from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.errors import ApiError
from qrza.core.mail import AppLinks, Mailer
from qrza.core.rate_limit import client_key
from qrza.core.signing_keys import SigningKeys
from qrza.modules.auth.domain.errors import NotAuthenticatedError
from qrza.modules.auth.domain.model import AuthenticatedUser
from qrza.modules.auth.service import accounts
from qrza.modules.auth.service.passwords import PasswordWork


async def session_factory(request: Request) -> async_sessionmaker[AsyncSession]:
    factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    return factory


async def signing_keys(request: Request) -> SigningKeys:
    keys: SigningKeys = request.app.state.signing_keys
    return keys


async def password_work(request: Request) -> PasswordWork:
    work: PasswordWork = request.app.state.password_work
    return work


async def mailer(request: Request) -> Mailer:
    sender: Mailer = request.app.state.mailer
    return sender


async def app_links(request: Request) -> AppLinks:
    links: AppLinks = request.app.state.app_links
    return links


async def client_info(request: Request) -> accounts.ClientInfo:
    host = request.client.host if request.client else None
    return accounts.ClientInfo.from_request(host, request.headers.get("user-agent"))


async def client_ip(request: Request) -> str:
    """The client's address as rate limits count it (an IPv6 client by its /64).

    ``request.client`` is the TCP peer unless the server was told to trust a
    proxy's X-Forwarded-For (QRZA_TRUSTED_PROXY_IPS, applied by gunicorn).
    """
    return client_key(request.client.host if request.client else None)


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
            await session_factory(request), await signing_keys(request), token.strip()
        )
    except NotAuthenticatedError:
        raise unauthenticated(token_given=True) from None


CurrentUser = Annotated[AuthenticatedUser, Depends(require_user)]
