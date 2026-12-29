"""Request dependencies: the authenticated caller and what the use cases need.

All of them are ``async def``: FastAPI runs a plain ``def`` dependency in the
thread pool, which password hashing also uses, so a sync one would queue behind
a burst of sign-ins.
"""

from http import HTTPStatus
from typing import Annotated

from fastapi import Depends, Request
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.errors import ApiError
from qrza.core.ip_location import IpCities
from qrza.core.mail import AppLinks, Mailer
from qrza.core.rate_limit import RateRule, client_key, enforce
from qrza.core.signing_keys import SigningKeys
from qrza.modules.auth.domain.errors import NotAuthenticatedError
from qrza.modules.auth.domain.model import AuthenticatedUser
from qrza.modules.auth.service import accounts
from qrza.modules.auth.service.passwords import PasswordWork
from qrza.modules.auth.service.sign_in_mail import SignInMail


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


async def ip_cities(request: Request) -> IpCities:
    cities: IpCities = request.app.state.ip_cities
    return cities


async def sign_in_mail(request: Request) -> SignInMail:
    return SignInMail(mailer=await mailer(request), cities=await ip_cities(request))


async def client_info(request: Request) -> accounts.ClientInfo:
    host = request.client.host if request.client else None
    return accounts.ClientInfo.from_request(host, request.headers.get("user-agent"))


async def client_ip(request: Request) -> str:
    """The client's address as rate limits count it (an IPv6 client by its /64).

    ``request.client`` is the TCP peer unless the server was told to trust a
    proxy's X-Forwarded-For (QRZA_TRUSTED_PROXY_IPS, applied by gunicorn).
    """
    return client_key(request.client.host if request.client else None)


# Every signed-in request, per user and minute (API spec 1.5), on top of each
# route's own limits.
READS_PER_USER = 600
WRITES_PER_USER = 120
_READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


async def _limit_requests(request: Request, user: AuthenticatedUser) -> None:
    """Count the request against the caller's read or write budget. Unlike the
    routes' own limits this one fails open: with Redis down every signed-in
    read would fail, and the limits that guard against guessing still close."""
    read = request.method in _READ_METHODS
    rule = RateRule(
        "requests_read:user" if read else "requests_write:user",
        str(user.user_id),
        READS_PER_USER if read else WRITES_PER_USER,
    )
    redis: Redis = request.app.state.redis
    try:
        await enforce(redis, [rule])
    except ApiError as error:
        if error.status != HTTPStatus.SERVICE_UNAVAILABLE:
            raise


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
    token's version is the user's current one and its session is not revoked;
    then counts the request against the user's read or write limit (429 past it).
    """
    header = request.headers.get("authorization")
    if not header:
        raise unauthenticated(token_given=False)
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise unauthenticated(token_given=False)
    try:
        user = await accounts.authenticate(
            await session_factory(request), await signing_keys(request), token.strip()
        )
    except NotAuthenticatedError:
        raise unauthenticated(token_given=True) from None
    await _limit_requests(request, user)
    return user


CurrentUser = Annotated[AuthenticatedUser, Depends(require_user)]
