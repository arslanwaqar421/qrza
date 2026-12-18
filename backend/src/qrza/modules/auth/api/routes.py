"""/api/v1/auth: sign-up, sign-in, token refresh and sign-out.

Sign-up, sign-in and refresh are rate limited per client IP (every attempt
counts), and sign-in also per email from one client IP (tight) and per email from
anywhere (looser), where only failed attempts count, so a user's own successful
sign-ins never use up the budget. A stranger guessing from one address therefore
cannot lock the owner out; only many addresses together can reach the per-email
limit. Windows are fixed, one minute, kept in Redis. Token responses are never
cached. Every failed sign-in or refresh gets the same response whatever the cause.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.errors import ApiError
from qrza.core.rate_limit import RateRule, enforce, refund, reserve
from qrza.core.signing_keys import SigningKeys
from qrza.modules.auth.api.dependencies import (
    CurrentUser,
    client_info,
    client_ip,
    password_work,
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
    PasswordHashingBusyError,
)
from qrza.modules.auth.domain.model import SignedIn, TokenPair
from qrza.modules.auth.service import accounts
from qrza.modules.auth.service.passwords import PasswordWork

router = APIRouter(prefix="/auth", tags=["auth"])

# Per minute.
LOGIN_PER_EMAIL_AND_IP = 10
LOGIN_PER_EMAIL = 50
LOGIN_PER_IP = 30
REGISTER_PER_IP = 10
REFRESH_PER_IP = 60

Sessions = Annotated[async_sessionmaker[AsyncSession], Depends(session_factory)]
Keys = Annotated[SigningKeys, Depends(signing_keys)]
Client = Annotated[accounts.ClientInfo, Depends(client_info)]
ClientIp = Annotated[str, Depends(client_ip)]
Work = Annotated[PasswordWork, Depends(password_work)]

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


def _busy() -> ApiError:
    return ApiError(503, "service_unavailable", "Try again shortly.", headers={"Retry-After": "1"})


@router.post("/register", status_code=status.HTTP_201_CREATED, response_model=SignInResponse)
async def register(
    *,
    body: RegisterRequest,
    request: Request,
    response: Response,
    sessions: Sessions,
    keys: Keys,
    work: Work,
    client: Client,
    ip: ClientIp,
) -> SignInResponse:
    await enforce(_redis(request), [RateRule("register:ip", ip, REGISTER_PER_IP)])
    try:
        signed_in = await accounts.register(
            sessions,
            keys,
            work,
            email=body.email,
            password=body.password,
            display_name=body.display_name,
            client=client,
        )
    except EmailTakenError:
        # Known and accepted for now: a 409 tells the caller the email has an
        # account (enumeration), limited by the per-IP sign-up rate limit. It goes
        # away when sign-up confirms the email before creating the account.
        raise ApiError(
            409, "email_unavailable", "This email cannot be used to create an account."
        ) from None
    except PasswordHashingBusyError:
        raise _busy() from None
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
    work: Work,
    client: Client,
    ip: ClientIp,
) -> SignInResponse:
    redis = _redis(request)
    await enforce(redis, [RateRule("login:ip", ip, LOGIN_PER_IP)])
    # Reserved before the password check so parallel guesses cannot overshoot the
    # limits, and given back unless the attempt fails.
    pair_slot = await reserve(
        redis, RateRule("login:email-ip", f"{ip}\n{body.email}", LOGIN_PER_EMAIL_AND_IP)
    )
    try:
        email_slot = await reserve(redis, RateRule("login:email", body.email, LOGIN_PER_EMAIL))
    except ApiError:
        await refund(redis, pair_slot)
        raise
    failed = False
    try:
        signed_in = await accounts.login(
            sessions, keys, work, email=body.email, password=body.password, client=client
        )
    except InvalidCredentialsError:
        failed = True
        raise _invalid_credentials() from None
    except PasswordHashingBusyError:
        raise _busy() from None
    finally:
        if not failed:
            await refund(redis, pair_slot)
            await refund(redis, email_slot)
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
    ip: ClientIp,
) -> TokenResponse:
    await enforce(_redis(request), [RateRule("refresh:ip", ip, REFRESH_PER_IP)])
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
