"""/api/v1/auth: sign-up, sign-in (password or Google), token refresh, sign-out,
email verification, password reset and change, and the public signing keys.

Sign-up, sign-in and refresh are rate limited per client IP (every attempt
counts), and sign-in also per email from one client IP (tight) and per email from
anywhere (looser), where only failed attempts count, so a user's own successful
sign-ins never use up the budget. A stranger guessing from one address therefore
cannot lock the owner out; only many addresses together can reach the per-email
limit. Windows are fixed, one minute, kept in Redis. Token responses are never
cached. Every failed sign-in or refresh gets the same response whatever the cause.

A deactivated account's correct password (or linked Google identity) gets 409
``account_deactivated`` with a ten-minute ``reactivation_ticket``; ``/reactivate``
redeems it for a new session. An account whose deletion was requested gets 409
``account_deletion_requested`` with a ``cancellation_ticket`` for
``/cancel-deletion`` in the same way, until its 30 days are over (then 401). A
wrong password stays the generic 401.

A sign-in to an existing account from an unfamiliar device or place mails its
verified address, and verifying an address (or creating an account with Google)
mails a welcome; neither changes any response.

Asking for a password reset answers 202 with no body before anything is looked
up (the work runs after the response), so neither the answer nor its timing says
whether the email has an account. An invalid, expired or used verification or
reset token always gets the same 410.

Changing the password needs the current one (every attempt counts against a
per-user limit) and ends every other sign-in; the caller's own access token
stops working too, so the client refreshes it with its refresh token, which
stays valid. The JWK Set is public and may be cached for a few minutes.

Google sign-in (``/oauth/{provider}``, only ``google`` for now): every failure to
trust the provider's answer (token, nonce, state or code) gets the same 401. A
verified Google email that already has an account gets 409
``account_exists_link_required``, never a silent merge. The admin web's callback
is called by its server, which keeps the tokens in its own cookies, so it answers
the token pair like the app's sign-in. The start answers a browser binding in the
``X-OAuth-Binding`` header, never in a URL, and the callback needs it back in the
same header: the state and code in a leaked redirect URL sign nobody in
(docs/decisions.md).

The admin web reads the account's sign-in methods (``GET /identities``) and links
Google with the same code flow (``/identities/{provider}/authorize`` and
``/finish``). Finishing answers 400 for ``oauth_failed``, not 401: the caller is
signed in, and the admin takes a 401 there for a lost session.
"""

import uuid
from collections.abc import Awaitable
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Annotated

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    Header,
    Query,
    Request,
    Response,
    status,
)
from fastapi.responses import JSONResponse, RedirectResponse
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.errors import ApiError
from qrza.core.ip_location import IpCities
from qrza.core.logging import get_logger
from qrza.core.mail import AppLinks, Mailer
from qrza.core.rate_limit import RateRule, enforce, refund, reserve, within_limits
from qrza.core.signing_keys import SigningKeys, jwks
from qrza.modules.auth.api.dependencies import (
    CurrentUser,
    app_links,
    client_info,
    client_ip,
    ip_cities,
    mailer,
    password_work,
    session_factory,
    sign_in_mail,
    signing_keys,
    unauthenticated,
)
from qrza.modules.auth.api.schemas import (
    AUTHORIZATION_CODE_MAX_LENGTH,
    OAUTH_VALUE_MAX_LENGTH,
    OAUTH_VALUE_MIN_LENGTH,
    SINGLE_USE_TOKEN_PATTERN,
    AccountResponse,
    AuthorizationUrlResponse,
    CancelDeletionRequest,
    ChangePasswordRequest,
    FinishWebLinkRequest,
    ForgotPasswordRequest,
    IdentityListResponse,
    IdentityResponse,
    LinkIdentityRequest,
    LoginRequest,
    OAuthNonceResponse,
    OAuthSignInRequest,
    ReactivateRequest,
    RefreshRequest,
    RegisterRequest,
    ResetPasswordRequest,
    SessionListResponse,
    SessionResponse,
    SignInResponse,
    TokenResponse,
    VerifyEmailRequest,
)
from qrza.modules.auth.domain.errors import (
    AccountDeactivatedError,
    AccountDeletionRequestedError,
    AccountExistsLinkRequiredError,
    EmailTakenError,
    IdentityAlreadyLinkedError,
    IdentityNotFoundError,
    InvalidCredentialsError,
    InvalidIdTokenError,
    InvalidRefreshTokenError,
    InvalidSingleUseTokenError,
    LastSignInMethodError,
    NotAuthenticatedError,
    PasswordHashingBusyError,
    ProviderAlreadyLinkedError,
    ProviderEmailNotVerifiedError,
    ReauthenticationRequiredError,
    SessionNotFoundError,
    SignInProviderUnavailableError,
    WrongCurrentPasswordError,
)
from qrza.modules.auth.domain.model import AuthenticatedUser, SignedIn, TokenPair
from qrza.modules.auth.service import accounts, identities, oauth, verification
from qrza.modules.auth.service.google import GoogleSignIn
from qrza.modules.auth.service.passwords import PasswordWork
from qrza.modules.auth.service.sign_in_mail import SignInMail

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
# Google sign-in, per IP: asking for a nonce, signing in with an ID token, and
# the web's start and finish, each.
OAUTH_PER_IP = 30
# Linking (including starting and finishing a web link) and unlinking, per user.
IDENTITY_CHANGES_PER_USER = 10
# The browser binding of the admin web's Google sign-in and link: answered by the
# start, sent back to finish (by the admin's server, which keeps it in a cookie).
OAUTH_BINDING_HEADER = "X-OAuth-Binding"
# Clients and proxies may keep the JWK Set this long (seconds); a rotation keeps
# the previous key verifying far longer than this.
JWKS_MAX_AGE = 300

Sessions = Annotated[async_sessionmaker[AsyncSession], Depends(session_factory)]
Keys = Annotated[SigningKeys, Depends(signing_keys)]
Client = Annotated[accounts.ClientInfo, Depends(client_info)]
ClientIp = Annotated[str, Depends(client_ip)]
Cities = Annotated[IpCities, Depends(ip_cities)]
Work = Annotated[PasswordWork, Depends(password_work)]
Mail = Annotated[Mailer, Depends(mailer)]
Links = Annotated[AppLinks, Depends(app_links)]
SignInMails = Annotated[SignInMail, Depends(sign_in_mail)]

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


def _account_deactivated(error: AccountDeactivatedError) -> ApiError:
    return ApiError(
        409,
        "account_deactivated",
        "This account is deactivated. Confirm to reactivate it.",
        extensions={
            "reactivation_ticket": error.ticket,
            "reactivation_expires_at": error.expires_at.isoformat(),
        },
        headers=NO_STORE,
    )


def _account_deletion_requested(error: AccountDeletionRequestedError) -> ApiError:
    return ApiError(
        409,
        "account_deletion_requested",
        "This account will be deleted. Confirm to cancel the deletion.",
        extensions={
            "cancellation_ticket": error.ticket,
            "cancellation_expires_at": error.expires_at.isoformat(),
            "deletion_at": error.deletion_at.isoformat(),
        },
        headers=NO_STORE,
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
    client: Client,
    ip: ClientIp,
    mail: Mail,
    links: Links,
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
    sign_in_mails: SignInMails,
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
            sessions,
            keys,
            work,
            email=body.email,
            password=body.password,
            client=client,
            mail=sign_in_mails,
        )
    except InvalidCredentialsError:
        failed = True
        raise _invalid_credentials() from None
    except AccountDeactivatedError as deactivated:
        # The password was right, so this is not a failed attempt.
        raise _account_deactivated(deactivated) from None
    except AccountDeletionRequestedError as leaving:
        raise _account_deletion_requested(leaving) from None
    except PasswordHashingBusyError:
        raise _busy() from None
    finally:
        if not failed:
            await refund(redis, pair_slot)
            await refund(redis, email_slot)
    response.headers.update(NO_STORE)
    return _sign_in_response(signed_in)


@router.post("/reactivate", response_model=SignInResponse)
async def reactivate(
    *,
    body: ReactivateRequest,
    request: Request,
    response: Response,
    sessions: Sessions,
    keys: Keys,
    client: Client,
    ip: ClientIp,
    sign_in_mails: SignInMails,
) -> SignInResponse:
    await enforce(_redis(request), [RateRule("reactivate:ip", ip, LOGIN_PER_IP)])
    try:
        signed_in = await accounts.reactivate(
            sessions, keys, ticket=body.ticket, client=client, mail=sign_in_mails
        )
    except InvalidSingleUseTokenError:
        raise _invalid_token() from None
    response.headers.update(NO_STORE)
    return _sign_in_response(signed_in)


@router.post("/cancel-deletion", response_model=SignInResponse)
async def cancel_deletion(
    *,
    body: CancelDeletionRequest,
    request: Request,
    response: Response,
    sessions: Sessions,
    keys: Keys,
    client: Client,
    ip: ClientIp,
    sign_in_mails: SignInMails,
) -> SignInResponse:
    await enforce(_redis(request), [RateRule("cancel_deletion:ip", ip, LOGIN_PER_IP)])
    try:
        signed_in = await accounts.cancel_deletion(
            sessions, keys, ticket=body.ticket, client=client, mail=sign_in_mails
        )
    except InvalidSingleUseTokenError:
        raise _invalid_token() from None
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


def _google(request: Request, provider: str, *, web: bool = False) -> GoogleSignIn:
    """The provider's sign-in, or 404 when it is unknown or not configured."""
    google: GoogleSignIn | None = request.app.state.google
    if provider != "google" or google is None or (web and google.web is None):
        raise ApiError(404, "oauth_provider_not_found", "This sign-in provider is not available.")
    return google


async def _provider_sign_in(
    response: Response, signing_in: Awaitable[tuple[SignedIn, bool]]
) -> SignInResponse:
    """Answer a provider sign-in: 201 for a new account, else 200."""
    try:
        signed_in, created = await signing_in
    except (InvalidIdTokenError, InvalidCredentialsError):
        raise ApiError(
            401, "oauth_failed", "Sign-in with the provider failed. Try again."
        ) from None
    except AccountDeactivatedError as deactivated:
        raise _account_deactivated(deactivated) from None
    except AccountDeletionRequestedError as leaving:
        raise _account_deletion_requested(leaving) from None
    except ProviderEmailNotVerifiedError:
        raise ApiError(
            403, "email_not_verified", "The provider has not verified this email."
        ) from None
    except AccountExistsLinkRequiredError:
        raise ApiError(
            409,
            "account_exists_link_required",
            "An account with this email exists. Sign in to it, then link this provider"
            " from settings.",
        ) from None
    except SignInProviderUnavailableError:
        raise _busy() from None
    response.headers.update(NO_STORE)
    if created:
        response.status_code = status.HTTP_201_CREATED
    return _sign_in_response(signed_in)


@router.post("/oauth/nonce", response_model=OAuthNonceResponse)
async def oauth_nonce(*, request: Request, response: Response, ip: ClientIp) -> OAuthNonceResponse:
    redis = _redis(request)
    await enforce(redis, [RateRule("oauth_nonce:ip", ip, OAUTH_PER_IP)])
    try:
        nonce, expires_at = await oauth.issue_nonce(redis)
    except SignInProviderUnavailableError:
        raise _busy() from None
    response.headers.update(NO_STORE)
    return OAuthNonceResponse(nonce=nonce, expires_at=expires_at)


@router.post(
    "/oauth/{provider}",
    response_model=SignInResponse,
    responses={201: {"model": SignInResponse, "description": "A new account"}},
)
async def oauth_sign_in(
    *,
    provider: str,
    body: OAuthSignInRequest,
    request: Request,
    response: Response,
    sessions: Sessions,
    keys: Keys,
    client: Client,
    ip: ClientIp,
    sign_in_mails: SignInMails,
) -> SignInResponse:
    google = _google(request, provider)
    redis = _redis(request)
    await enforce(redis, [RateRule("oauth_sign_in:ip", ip, OAUTH_PER_IP)])
    return await _provider_sign_in(
        response,
        oauth.sign_in_with_id_token(
            sessions,
            keys,
            redis,
            google,
            id_token=body.id_token,
            nonce=body.nonce,
            client=client,
            mail=sign_in_mails,
        ),
    )


def _reauthentication_required() -> ApiError:
    return ApiError(
        403, "reauthentication_required", "Sign in again to change your linked sign-in methods."
    )


async def _limit_identity_changes(redis: Redis, user: AuthenticatedUser) -> None:
    await enforce(
        redis, [RateRule("identity_change:user", str(user.user_id), IDENTITY_CHANGES_PER_USER)]
    )


def _identity_response(linked: identities.LinkedIdentity) -> IdentityResponse:
    return IdentityResponse(
        provider=linked.provider, provider_email=linked.provider_email, linked_at=linked.linked_at
    )


def _identity_already_linked() -> ApiError:
    return ApiError(409, "identity_already_linked", "This account is already linked to a user.")


def _provider_already_linked() -> ApiError:
    return ApiError(409, "provider_already_linked", "Another account of this provider is linked.")


@router.get("/identities", response_model=IdentityListResponse)
async def list_identities(
    *, response: Response, user: CurrentUser, sessions: Sessions
) -> IdentityListResponse:
    methods = await identities.sign_in_methods(sessions, user)
    response.headers.update(NO_STORE)
    return IdentityListResponse(
        items=[_identity_response(linked) for linked in methods.identities],
        has_password=methods.has_password,
    )


@router.post("/identities/{provider}/authorize", response_model=AuthorizationUrlResponse)
async def authorize_identity_link(
    *,
    provider: str,
    request: Request,
    response: Response,
    user: CurrentUser,
    sessions: Sessions,
) -> AuthorizationUrlResponse:
    google = _google(request, provider, web=True)
    redis = _redis(request)
    await _limit_identity_changes(redis, user)
    try:
        url, binding = await identities.start_web_link(sessions, redis, google, user)
    except ReauthenticationRequiredError:
        raise _reauthentication_required() from None
    except ProviderAlreadyLinkedError:
        raise _provider_already_linked() from None
    except SignInProviderUnavailableError:
        raise _busy() from None
    response.headers.update(NO_STORE)
    response.headers[OAUTH_BINDING_HEADER] = binding
    return AuthorizationUrlResponse(authorization_url=url)


@router.post(
    "/identities/{provider}/finish",
    status_code=status.HTTP_201_CREATED,
    response_model=IdentityResponse,
)
async def finish_identity_link(
    *,
    provider: str,
    body: FinishWebLinkRequest,
    binding: Annotated[str | None, Header(alias=OAUTH_BINDING_HEADER)] = None,
    request: Request,
    response: Response,
    user: CurrentUser,
    sessions: Sessions,
) -> IdentityResponse:
    google = _google(request, provider, web=True)
    redis = _redis(request)
    await _limit_identity_changes(redis, user)
    try:
        linked = await identities.finish_web_link(
            sessions, redis, google, user, code=body.code, state=body.state, binding=binding
        )
    except ReauthenticationRequiredError:
        raise _reauthentication_required() from None
    except InvalidIdTokenError:
        raise ApiError(
            400, "oauth_failed", "Linking with the provider failed. Try again."
        ) from None
    except IdentityAlreadyLinkedError:
        raise _identity_already_linked() from None
    except ProviderAlreadyLinkedError:
        raise _provider_already_linked() from None
    except SignInProviderUnavailableError:
        raise _busy() from None
    response.headers.update(NO_STORE)
    return _identity_response(linked)


@router.post(
    "/identities",
    status_code=status.HTTP_201_CREATED,
    response_model=IdentityResponse,
)
async def link_identity(
    *,
    body: LinkIdentityRequest,
    request: Request,
    response: Response,
    user: CurrentUser,
    sessions: Sessions,
) -> IdentityResponse:
    google = _google(request, body.provider)
    redis = _redis(request)
    await _limit_identity_changes(redis, user)
    try:
        linked = await identities.link_google(
            sessions, redis, google, user, id_token=body.id_token, nonce=body.nonce
        )
    except ReauthenticationRequiredError:
        raise _reauthentication_required() from None
    except InvalidIdTokenError:
        raise ApiError(
            401, "oauth_failed", "Sign-in with the provider failed. Try again."
        ) from None
    except IdentityAlreadyLinkedError:
        raise _identity_already_linked() from None
    except ProviderAlreadyLinkedError:
        raise _provider_already_linked() from None
    except SignInProviderUnavailableError:
        raise _busy() from None
    response.headers.update(NO_STORE)
    return _identity_response(linked)


@router.delete("/identities/{provider}", status_code=status.HTTP_204_NO_CONTENT)
async def unlink_identity(
    *, provider: str, request: Request, user: CurrentUser, sessions: Sessions
) -> Response:
    if provider != "google":
        raise ApiError(404, "oauth_provider_not_found", "This sign-in provider is not available.")
    await _limit_identity_changes(_redis(request), user)
    try:
        await identities.unlink(sessions, user, provider)
    except ReauthenticationRequiredError:
        raise _reauthentication_required() from None
    except IdentityNotFoundError:
        raise ApiError(404, "identity_not_found", "This provider is not linked.") from None
    except LastSignInMethodError:
        raise ApiError(
            409,
            "last_sign_in_method",
            "This is your only way to sign in. Set a password or link another method first.",
        ) from None
    return Response(status_code=status.HTTP_204_NO_CONTENT, headers=NO_STORE)


@router.get("/oauth/{provider}/authorize", status_code=status.HTTP_302_FOUND)
async def oauth_authorize(*, provider: str, request: Request, ip: ClientIp) -> Response:
    google = _google(request, provider, web=True)
    redis = _redis(request)
    await enforce(redis, [RateRule("oauth_authorize:ip", ip, OAUTH_PER_IP)])
    try:
        url, binding = await oauth.start_web_sign_in(redis, google)
    except SignInProviderUnavailableError:
        raise _busy() from None
    return RedirectResponse(
        url,
        status_code=status.HTTP_302_FOUND,
        headers={**NO_STORE, OAUTH_BINDING_HEADER: binding},
    )


@router.get(
    "/oauth/{provider}/callback",
    response_model=SignInResponse,
    responses={201: {"model": SignInResponse, "description": "A new account"}},
)
async def oauth_callback(
    *,
    provider: str,
    code: Annotated[str, Query(min_length=1, max_length=AUTHORIZATION_CODE_MAX_LENGTH)],
    state: Annotated[
        str,
        Query(
            min_length=OAUTH_VALUE_MIN_LENGTH,
            max_length=OAUTH_VALUE_MAX_LENGTH,
            pattern=SINGLE_USE_TOKEN_PATTERN,
        ),
    ],
    binding: Annotated[str | None, Header(alias=OAUTH_BINDING_HEADER)] = None,
    request: Request,
    response: Response,
    sessions: Sessions,
    keys: Keys,
    client: Client,
    ip: ClientIp,
    sign_in_mails: SignInMails,
) -> SignInResponse:
    google = _google(request, provider, web=True)
    redis = _redis(request)
    await enforce(redis, [RateRule("oauth_callback:ip", ip, OAUTH_PER_IP)])
    return await _provider_sign_in(
        response,
        oauth.finish_web_sign_in(
            sessions,
            keys,
            redis,
            google,
            code=code,
            state=state,
            binding=binding,
            client=client,
            mail=sign_in_mails,
        ),
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(user: CurrentUser, sessions: Sessions) -> Response:
    await accounts.logout(sessions, user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/sessions", response_model=SessionListResponse)
async def list_sessions(
    user: CurrentUser, sessions: Sessions, cities: Cities, response: Response
) -> SessionListResponse:
    live = await accounts.list_sessions(sessions, user)
    response.headers.update(NO_STORE)
    return SessionListResponse(
        items=[
            SessionResponse(
                **asdict(item),
                **asdict(cities.locate(item.ip_address)),
                current=item.id == user.session_id,
            )
            for item in live
        ]
    )


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_session(session_id: uuid.UUID, user: CurrentUser, sessions: Sessions) -> Response:
    try:
        await accounts.revoke_session(sessions, user, session_id)
    except SessionNotFoundError:
        raise ApiError(404, "session_not_found", "This session was not found.") from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/logout-all", status_code=status.HTTP_204_NO_CONTENT)
async def logout_all(user: CurrentUser, sessions: Sessions) -> Response:
    await accounts.logout_all(sessions, user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/email/verify", status_code=status.HTTP_204_NO_CONTENT)
async def verify_email(
    *, body: VerifyEmailRequest, request: Request, sessions: Sessions, mail: Mail, ip: ClientIp
) -> Response:
    await enforce(_redis(request), [RateRule("verify:ip", ip, VERIFY_PER_IP)])
    try:
        await verification.verify_email(sessions, mail, body.token)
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
    *, body: ResetPasswordRequest, request: Request, sessions: Sessions, work: Work, ip: ClientIp
) -> Response:
    await enforce(_redis(request), [RateRule("reset:ip", ip, EMAIL_FLOW_PER_IP)])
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
