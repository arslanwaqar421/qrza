"""/api/v1/auth: sign-up, sign-in, token refresh, sign-out, email verification,
password reset and change, and the public signing keys.

Sign-up, sign-in and refresh are rate limited per client IP (every attempt
counts), and sign-in also per email from one client IP (tight) and per email from
anywhere (looser), where only failed attempts count, so a user's own successful
sign-ins never use up the budget. A stranger guessing from one address therefore
cannot lock the owner out; only many addresses together can reach the per-email
limit. Windows are fixed, one minute, kept in Redis. Token responses are never
cached. Every failed sign-in or refresh gets the same response whatever the cause.

Asking for a password reset answers 202 with no body before anything is looked
up (the work runs after the response), so neither the answer nor its timing says
whether the email has an account. An invalid, expired or used verification or
reset token always gets the same 410.

Changing the password needs the current one (every attempt counts against a
per-user limit) and ends every other sign-in; the caller's own access token
stops working too, so the client refreshes it with its refresh token, which
stays valid. The JWK Set is public and may be cached for a few minutes.
"""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response, status
from fastapi.responses import JSONResponse
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.errors import ApiError
from qrza.core.logging import get_logger
from qrza.core.mail import AppLinks, Mailer
from qrza.core.rate_limit import RateRule, enforce, refund, reserve, within_limits
from qrza.core.signing_keys import SigningKeys, jwks
from qrza.modules.auth.api.dependencies import (
    CurrentUser,
    app_links,
    breached_passwords,
    client_info,
    client_ip,
    mailer,
    password_work,
    session_factory,
    signing_keys,
    unauthenticated,
)
from qrza.modules.auth.api.schemas import (
    AccountResponse,
    ChangePasswordRequest,
    ForgotPasswordRequest,
    LoginRequest,
    RefreshRequest,
    RegisterRequest,
    ResetPasswordRequest,
    SignInResponse,
    TokenResponse,
    VerifyEmailRequest,
)
from qrza.modules.auth.domain.errors import (
    BreachedPasswordError,
    EmailTakenError,
    InvalidCredentialsError,
    InvalidRefreshTokenError,
    InvalidSingleUseTokenError,
    NotAuthenticatedError,
    PasswordHashingBusyError,
    WrongCurrentPasswordError,
)
from qrza.modules.auth.domain.model import SignedIn, TokenPair
from qrza.modules.auth.service import accounts, verification
from qrza.modules.auth.service.breached import BreachedPasswords
from qrza.modules.auth.service.passwords import PasswordWork

router = APIRouter(prefix="/auth", tags=["auth"])

# Per minute.
LOGIN_PER_EMAIL_AND_IP = 10
LOGIN_PER_EMAIL = 50
LOGIN_PER_IP = 30
REGISTER_PER_IP = 10
REFRESH_PER_IP = 60
# Password reset (asking and choosing the new password) and resending the
# verification mail: per IP and per email (the signed-in user, for a resend).
EMAIL_FLOW_PER_IP = 5
EMAIL_FLOW_PER_EMAIL = 5
# And over an hour, so a steady trickle cannot fill someone's inbox.
EMAIL_FLOW_PER_EMAIL_HOURLY = 10
HOUR_SECONDS = 3600
# Verifying needs a token from a mail, so it is only limited per IP.
VERIFY_PER_IP = 10
# Changing the password, per user: every attempt counts, so the current password
# cannot be guessed through it faster than through sign-in.
PASSWORD_CHANGE_PER_USER = 5
PASSWORD_CHANGE_PER_USER_HOURLY = 20
# Clients and proxies may keep the JWK Set this long (seconds); a rotation keeps
# the previous key verifying far longer than this.
JWKS_MAX_AGE = 300

Sessions = Annotated[async_sessionmaker[AsyncSession], Depends(session_factory)]
Keys = Annotated[SigningKeys, Depends(signing_keys)]
Client = Annotated[accounts.ClientInfo, Depends(client_info)]
ClientIp = Annotated[str, Depends(client_ip)]
Work = Annotated[PasswordWork, Depends(password_work)]
Breaches = Annotated[BreachedPasswords, Depends(breached_passwords)]
Mail = Annotated[Mailer, Depends(mailer)]
Links = Annotated[AppLinks, Depends(app_links)]

NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}

log = get_logger(__name__)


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


def _invalid_token() -> ApiError:
    return ApiError(410, "token_invalid", "This link is invalid or has expired.")


def _breached() -> ApiError:
    return ApiError(
        422,
        "password_breached",
        "This password has appeared in a data breach, so it isn't safe to use. Choose another.",
    )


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
    breaches: Breaches,
    client: Client,
    ip: ClientIp,
    mail: Mail,
    links: Links,
) -> SignInResponse:
    await enforce(_redis(request), [RateRule("register:ip", ip, REGISTER_PER_IP)])
    try:
        await breaches.check(body.password)
    except BreachedPasswordError:
        raise _breached() from None
    try:
        signed_in = await accounts.register(
            sessions,
            keys,
            work,
            email=body.email,
            password=body.password,
            display_name=body.display_name,
            client=client,
            mailer=mail,
            links=links,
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
        # Not shown: the headers would tell anyone how many failed sign-ins any
        # email had this minute.
        email_slot = await reserve(
            redis, RateRule("login:email", body.email, LOGIN_PER_EMAIL), shown=False
        )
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


@router.post("/email/verify", status_code=status.HTTP_204_NO_CONTENT)
async def verify_email(
    *, body: VerifyEmailRequest, request: Request, sessions: Sessions, ip: ClientIp
) -> Response:
    await enforce(_redis(request), [RateRule("verify:ip", ip, VERIFY_PER_IP)])
    try:
        await verification.verify_email(sessions, body.token)
    except InvalidSingleUseTokenError:
        raise _invalid_token() from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/email/resend-verification", status_code=status.HTTP_202_ACCEPTED)
async def resend_verification(
    *,
    user: CurrentUser,
    request: Request,
    sessions: Sessions,
    mail: Mail,
    links: Links,
    ip: ClientIp,
) -> Response:
    await enforce(
        _redis(request),
        [
            RateRule("resend:ip", ip, EMAIL_FLOW_PER_IP),
            RateRule("resend:user", str(user.user_id), EMAIL_FLOW_PER_EMAIL),
            RateRule(
                "resend:user:hour",
                str(user.user_id),
                EMAIL_FLOW_PER_EMAIL_HOURLY,
                window_seconds=HOUR_SECONDS,
            ),
        ],
    )
    await verification.resend_verification(sessions, mail, links, user.user_id)
    return Response(status_code=status.HTTP_202_ACCEPTED)


async def _request_password_reset(
    sessions: async_sessionmaker[AsyncSession], mail: Mailer, links: AppLinks, email: str
) -> None:
    """Runs after the response is sent: a failure is logged, never shown."""
    try:
        await verification.request_password_reset(sessions, mail, links, email)
    except Exception as error:  # the caller already has its 202
        log.error("password_reset_request_failed", error=type(error).__name__)


@router.post("/password/forgot", status_code=status.HTTP_202_ACCEPTED)
async def forgot_password(
    *,
    body: ForgotPasswordRequest,
    request: Request,
    background: BackgroundTasks,
    sessions: Sessions,
    mail: Mail,
    links: Links,
    ip: ClientIp,
) -> Response:
    redis = _redis(request)
    await enforce(redis, [RateRule("forgot:ip", ip, EMAIL_FLOW_PER_IP)])
    # Over an address's own limits the answer stays 202 and no mail goes out: a 429
    # here would let anyone use up a victim's budget and block their real reset.
    if await within_limits(
        redis,
        [
            RateRule("forgot:email", body.email, EMAIL_FLOW_PER_EMAIL),
            RateRule(
                "forgot:email:hour",
                body.email,
                EMAIL_FLOW_PER_EMAIL_HOURLY,
                window_seconds=HOUR_SECONDS,
            ),
        ],
    ):
        background.add_task(_request_password_reset, sessions, mail, links, body.email)
    return Response(status_code=status.HTTP_202_ACCEPTED)


@router.post("/password/reset", status_code=status.HTTP_204_NO_CONTENT)
async def reset_password(
    *,
    body: ResetPasswordRequest,
    request: Request,
    sessions: Sessions,
    work: Work,
    breaches: Breaches,
    ip: ClientIp,
) -> Response:
    await enforce(_redis(request), [RateRule("reset:ip", ip, EMAIL_FLOW_PER_IP)])
    # Before the token is used, so it still works with another password.
    try:
        await breaches.check(body.new_password)
    except BreachedPasswordError:
        raise _breached() from None
    try:
        await verification.reset_password(
            sessions, work, token=body.token, new_password=body.new_password
        )
    except InvalidSingleUseTokenError:
        raise _invalid_token() from None
    except PasswordHashingBusyError:
        raise _busy() from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/password/change", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(
    *,
    body: ChangePasswordRequest,
    request: Request,
    user: CurrentUser,
    sessions: Sessions,
    work: Work,
    breaches: Breaches,
) -> Response:
    await enforce(
        _redis(request),
        [
            RateRule("password_change:user", str(user.user_id), PASSWORD_CHANGE_PER_USER),
            RateRule(
                "password_change:user:hour",
                str(user.user_id),
                PASSWORD_CHANGE_PER_USER_HOURLY,
                window_seconds=HOUR_SECONDS,
            ),
        ],
    )
    try:
        await breaches.check(body.new_password)
    except BreachedPasswordError:
        raise _breached() from None
    try:
        await accounts.change_password(
            sessions,
            work,
            user,
            current_password=body.current_password,
            new_password=body.new_password,
        )
    except WrongCurrentPasswordError:
        raise ApiError(
            400, "invalid_current_password", "The current password is incorrect."
        ) from None
    except NotAuthenticatedError:
        raise unauthenticated(token_given=True) from None
    except PasswordHashingBusyError:
        raise _busy() from None
    return Response(status_code=status.HTTP_204_NO_CONTENT, headers=NO_STORE)


@router.get("/.well-known/jwks.json")
async def signing_keys_jwks(keys: Keys) -> Response:
    return JSONResponse(
        jwks(keys, datetime.now(UTC)),
        headers={"Cache-Control": f"public, max-age={JWKS_MAX_AGE}"},
    )
