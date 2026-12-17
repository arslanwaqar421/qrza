"""/api/v1/auth: sign-up, sign-in, token refresh and sign-out.

Sign-up, sign-in and refresh are rate limited per client IP, and sign-in also
per email, in fixed one-minute windows kept in Redis. Token responses are never
cached. Every failed sign-in or refresh gets the same response whatever the cause.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.errors import ApiError
from qrza.core.rate_limit import RateRule, enforce
from qrza.core.signing_keys import SigningKeys
from qrza.modules.auth.api.dependencies import (
    CurrentUser,
    client_info,
    client_ip,
    session_factory,
    signing_keys,
)
from qrza.modules.auth.api.schemas import (
    AccountResponse,
    LoginRequest,
    RefreshRequest,
    RegisterRequest,
    SignInResponse,
    TokenResponse,
)
from qrza.modules.auth.domain.errors import (
    EmailTakenError,
    InvalidCredentialsError,
    InvalidRefreshTokenError,
)
from qrza.modules.auth.domain.model import SignedIn, TokenPair
from qrza.modules.auth.service import accounts

router = APIRouter(prefix="/auth", tags=["auth"])

# Per minute.
LOGIN_PER_EMAIL = 10
LOGIN_PER_IP = 30
REGISTER_PER_IP = 10
REFRESH_PER_IP = 60

Sessions = Annotated[async_sessionmaker[AsyncSession], Depends(session_factory)]
Keys = Annotated[SigningKeys, Depends(signing_keys)]
Client = Annotated[accounts.ClientInfo, Depends(client_info)]

NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


def _redis(request: Request) -> Redis:
    redis: Redis = request.app.state.redis
    return redis


def _token_response(pair: TokenPair) -> TokenResponse:
    return TokenResponse(
        access_token=pair.access_token,
        expires_in=pair.access_expires_in,
        refresh_token=pair.refresh_token,
        refresh_expires_at=pair.refresh_expires_at,
    )


def _sign_in_response(signed_in: SignedIn) -> SignInResponse:
    account = signed_in.account
    return SignInResponse(
        **_token_response(signed_in.tokens).model_dump(),
        user=AccountResponse(
            id=account.id,
            email=account.email,
            display_name=account.display_name,
            email_verified_at=account.email_verified_at,
            last_active_workspace_id=account.last_active_workspace_id,
        ),
    )


def _invalid_credentials() -> ApiError:
    return ApiError(401, "invalid_credentials", "The email or password is incorrect.")


def _invalid_refresh_token() -> ApiError:
    return ApiError(401, "invalid_refresh_token", "Sign in again.")


@router.post("/register", status_code=status.HTTP_201_CREATED, response_model=SignInResponse)
async def register(
    *,
    body: RegisterRequest,
    request: Request,
    response: Response,
    sessions: Sessions,
    keys: Keys,
    client: Client,
) -> SignInResponse:
    await enforce(_redis(request), [RateRule("register:ip", client_ip(request), REGISTER_PER_IP)])
    try:
        signed_in = await accounts.register(
            sessions,
            keys,
            email=body.email,
            password=body.password,
            display_name=body.display_name,
            client=client,
        )
    except EmailTakenError:
        raise ApiError(
            409, "email_unavailable", "This email cannot be used to create an account."
        ) from None
    response.headers.update(NO_STORE)
    return _sign_in_response(signed_in)


@router.post("/login", response_model=SignInResponse)
async def login(
    *,
    body: LoginRequest,
    request: Request,
    response: Response,
    sessions: Sessions,
    keys: Keys,
    client: Client,
) -> SignInResponse:
    await enforce(
        _redis(request),
        [
            RateRule("login:ip", client_ip(request), LOGIN_PER_IP),
            RateRule("login:email", body.email, LOGIN_PER_EMAIL),
        ],
    )
    try:
        signed_in = await accounts.login(
            sessions, keys, email=body.email, password=body.password, client=client
        )
    except InvalidCredentialsError:
        raise _invalid_credentials() from None
    response.headers.update(NO_STORE)
    return _sign_in_response(signed_in)


@router.post("/refresh", response_model=TokenResponse)
async def refresh(
    *,
    body: RefreshRequest,
    request: Request,
    response: Response,
    sessions: Sessions,
    keys: Keys,
    client: Client,
) -> TokenResponse:
    await enforce(_redis(request), [RateRule("refresh:ip", client_ip(request), REFRESH_PER_IP)])
    try:
        pair = await accounts.refresh(sessions, keys, body.refresh_token, client)
    except InvalidRefreshTokenError:
        raise _invalid_refresh_token() from None
    response.headers.update(NO_STORE)
    return _token_response(pair)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(user: CurrentUser, sessions: Sessions) -> Response:
    await accounts.logout(sessions, user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/logout-all", status_code=status.HTTP_204_NO_CONTENT)
async def logout_all(user: CurrentUser, sessions: Sessions) -> Response:
    await accounts.logout_all(sessions, user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
