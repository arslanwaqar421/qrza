"""Linking and unlinking a sign-in provider on the signed-in account (API spec 2.5).

Both need a sign-in on this session in the last five minutes, so a stolen access
token cannot add a lasting way in. The apps link with an ID token and nonce, the
admin web with its code flow (``start_web_link``, ``finish_web_link``). The user
row is locked for the check and the write, so two requests for one user take
turns. Unlinking is soft: the row stays with ``unlinked_at`` set, because
``UNIQUE (provider, provider_subject)`` would refuse a second row for the same
Google account.
"""

from dataclasses import dataclass
from datetime import datetime

from redis.asyncio import Redis
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.db import TenantContext, db_constraint, tenant_session
from qrza.core.ids import uuid7
from qrza.core.logging import get_logger
from qrza.modules.auth.domain.errors import (
    IdentityAlreadyLinkedError,
    IdentityNotFoundError,
    InvalidIdTokenError,
    LastSignInMethodError,
    ProviderAlreadyLinkedError,
    ReauthenticationRequiredError,
)
from qrza.modules.auth.domain.model import AuthenticatedUser
from qrza.modules.auth.repo import accounts as accounts_repo
from qrza.modules.auth.repo import identities as identities_repo
from qrza.modules.auth.service import accounts, oauth
from qrza.modules.auth.service.google import GoogleAccount, GoogleSignIn

REAUTH_SECONDS = 300

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class LinkedIdentity:
    provider: str
    provider_email: str | None
    linked_at: datetime


async def _require_recent_sign_in(session: AsyncSession, user: AuthenticatedUser) -> None:
    if not await accounts.signed_in_recently(session, user, REAUTH_SECONDS):
        raise ReauthenticationRequiredError


@dataclass(frozen=True, slots=True)
class SignInMethods:
    identities: list[LinkedIdentity]
    has_password: bool


async def _has_password(session: AsyncSession, user: AuthenticatedUser) -> bool:
    profile = await accounts_repo.own_profile(session)
    if profile is None or profile.email is None:
        return False
    login = await accounts_repo.find_login(session, profile.email)
    return login is not None and login.user_id == user.user_id and login.password_hash is not None


async def sign_in_methods(
    sessions: async_sessionmaker[AsyncSession], user: AuthenticatedUser
) -> SignInMethods:
    """The caller's linked identities and whether they can sign in with a password."""
    async with tenant_session(sessions, TenantContext(user_id=user.user_id)) as session:
        linked = [
            LinkedIdentity(
                provider=identity.provider,
                provider_email=identity.provider_email,
                linked_at=identity.linked_at,
            )
            for identity in await identities_repo.all_active(session)
        ]
        return SignInMethods(identities=linked, has_password=await _has_password(session, user))


async def link_google(
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    google: GoogleSignIn,
    user: AuthenticatedUser,
    *,
    id_token: str,
    nonce: str,
) -> LinkedIdentity:
    """Check the recent sign-in, use up the nonce, verify the ID token as sign-in
    does, then link its Google account to the caller."""
    context = TenantContext(user_id=user.user_id)
    # Before the nonce is spent, so a refused caller does not burn one.
    async with tenant_session(sessions, context) as session:
        await _require_recent_sign_in(session, user)
    if await oauth.take_nonce(redis, nonce) is None:
        raise InvalidIdTokenError
    account = await google.verify(id_token, audiences=google.client_ids, nonce=nonce)
    return await _link_account(sessions, user, account)


async def start_web_link(
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    google: GoogleSignIn,
    user: AuthenticatedUser,
) -> tuple[str, str]:
    """The Google URL and browser binding that start linking from the admin web."""
    async with tenant_session(sessions, TenantContext(user_id=user.user_id)) as session:
        await _require_recent_sign_in(session, user)
        if await identities_repo.active_of(session, identities_repo.GOOGLE) is not None:
            raise ProviderAlreadyLinkedError
    return await oauth.start_web_link(redis, google, user.user_id)


async def finish_web_link(
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    google: GoogleSignIn,
    user: AuthenticatedUser,
    *,
    code: str,
    state: str,
    binding: str | None,
) -> LinkedIdentity:
    """Check the recent sign-in, use up the state, then link the Google account
    the code stands for to the caller."""
    # Before the state is spent, so a refused caller can sign in again and retry.
    async with tenant_session(sessions, TenantContext(user_id=user.user_id)) as session:
        await _require_recent_sign_in(session, user)
    account = await oauth.account_from_web_link(
        redis, google, user.user_id, code=code, state=state, binding=binding
    )
    return await _link_account(sessions, user, account)


async def _link_account(
    sessions: async_sessionmaker[AsyncSession], user: AuthenticatedUser, account: GoogleAccount
) -> LinkedIdentity:
    """Link a verified Google account to the caller, with the user row locked."""
    context = TenantContext(user_id=user.user_id)
    provider = identities_repo.GOOGLE
    try:
        async with tenant_session(sessions, context) as session:
            await accounts_repo.lock_own_row(session)
            await _require_recent_sign_in(session, user)
            if await identities_repo.owner(session, provider, account.subject) is not None:
                raise IdentityAlreadyLinkedError
            if await identities_repo.active_of(session, provider) is not None:
                raise ProviderAlreadyLinkedError
            earlier = await identities_repo.find_own(session, provider, account.subject)
            if earlier is not None:
                linked_at = await identities_repo.reactivate(session, earlier.id, account.email)
            else:
                linked_at = await identities_repo.insert_identity(
                    session, uuid7(), provider, account.subject, account.email
                )
    except IntegrityError as error:
        if db_constraint(error) == identities_repo.IDENTITY_TAKEN_CONSTRAINT:
            raise IdentityAlreadyLinkedError from None
        raise
    log.info("identity_linked", user_id=str(user.user_id), provider=provider)
    return LinkedIdentity(provider=provider, provider_email=account.email, linked_at=linked_at)


async def unlink(
    sessions: async_sessionmaker[AsyncSession], user: AuthenticatedUser, provider: str
) -> None:
    """Soft-unlink the caller's identity at the provider, unless it is their last
    way to sign in. The check and the update share one transaction with the user
    row locked. Existing sessions stay signed in."""
    async with tenant_session(sessions, TenantContext(user_id=user.user_id)) as session:
        await accounts_repo.lock_own_row(session)
        await _require_recent_sign_in(session, user)
        identity = await identities_repo.active_of(session, provider)
        if identity is None:
            raise IdentityNotFoundError
        if (
            not await _has_password(session, user)
            and await identities_repo.count_other_active(session, provider) == 0
        ):
            raise LastSignInMethodError
        await identities_repo.mark_unlinked(session, identity.id)
    log.info("identity_unlinked", user_id=str(user.user_id), provider=provider)
