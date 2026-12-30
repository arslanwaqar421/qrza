"""Sign-up, sign-in, token refresh, sign-out and request authentication.

Each use case opens its own short transactions through ``tenant_session``. Before
a user is known, lookups use the definer functions that exist for exactly that
(``app.auth_user_for_login``, ``app.auth_session_for_refresh``); every write runs
with the user in context, so row-level security checks it.
"""

import ipaddress
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.db import (
    TenantContext,
    db_constraint,
    db_message,
    sqlstate,
    tenant_session,
)
from qrza.core.ids import uuid7
from qrza.core.logging import get_logger
from qrza.core.mail import AppLinks, EmailMessage, Mailer
from qrza.core.signing_keys import SigningKeys
from qrza.modules.auth.domain.errors import (
    AccountDeactivatedError,
    AccountDeletionRequestedError,
    AccountExistsLinkRequiredError,
    AccountNotActiveError,
    EmailTakenError,
    InvalidCredentialsError,
    InvalidRefreshTokenError,
    InvalidSingleUseTokenError,
    NotAuthenticatedError,
    OpenBalancesError,
    OwnsActiveWorkspaceError,
    ProviderEmailNotVerifiedError,
    ReauthenticationRequiredError,
    SessionNotFoundError,
    WrongCurrentPasswordError,
)
from qrza.modules.auth.domain.model import (
    AccountSummary,
    AuthenticatedUser,
    SignedIn,
    TokenPair,
)
from qrza.modules.auth.repo import accounts as accounts_repo
from qrza.modules.auth.repo import identities as identities_repo
from qrza.modules.auth.repo import sessions as sessions_repo
from qrza.modules.auth.repo import tokens as tokens_repo
from qrza.modules.auth.repo.accounts import OwnProfile
from qrza.modules.auth.service import tokens, verification
from qrza.modules.auth.service.passwords import PasswordWork, needs_rehash
from qrza.modules.auth.service.sign_in_mail import SignInMail

Sessions = async_sessionmaker[AsyncSession]

PERSONAL_WORKSPACE_NAME = "Personal"
USER_AGENT_MAX = 512
# How long a just-rotated refresh token may be presented again and get the same
# successor back, instead of counting as reuse.
REFRESH_GRACE_SECONDS = 30
# Asking for the account to be deleted needs a sign-in on this session this recent.
DELETION_REAUTH_SECONDS = 300

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class ClientInfo:
    """Where a sign-in comes from, stored with its session."""

    ip_address: str | None = None
    user_agent: str | None = None

    @classmethod
    def from_request(cls, host: str | None, user_agent: str | None) -> "ClientInfo":
        ip: str | None = None
        if host:
            try:
                ip = str(ipaddress.ip_address(host))
            except ValueError:
                ip = None
        agent = user_agent[:USER_AGENT_MAX] if user_agent else None
        return cls(ip_address=ip, user_agent=agent)


def _context(user_id: uuid.UUID | None = None) -> TenantContext:
    return TenantContext(user_id=user_id)


async def _start_session(
    session: AsyncSession, keys: SigningKeys, client: ClientInfo
) -> tuple[SignedIn, uuid.UUID]:
    """Create an auth session for the context user and issue both tokens."""
    profile = await accounts_repo.own_profile(session)
    if profile is None or profile.status != "active":
        raise InvalidCredentialsError
    session_id = uuid7()
    refresh_token, refresh_hash = tokens.new_refresh_token()
    refresh_expires_at = datetime.now(UTC) + tokens.REFRESH_TOKEN_TTL
    await sessions_repo.create_session(
        session,
        session_id,
        refresh_hash,
        refresh_expires_at,
        ip_address=client.ip_address,
        user_agent=client.user_agent,
    )
    access_token = tokens.issue_access_token(keys, profile.id, session_id, profile.token_version)
    signed_in = SignedIn(
        tokens=TokenPair(
            access_token=access_token,
            access_expires_in=int(tokens.ACCESS_TOKEN_TTL.total_seconds()),
            refresh_token=refresh_token,
            refresh_expires_at=refresh_expires_at,
        ),
        account=AccountSummary(
            id=profile.id,
            email=profile.email,
            display_name=profile.display_name,
            email_verified_at=profile.email_verified_at,
            last_active_workspace_id=profile.last_active_workspace_id,
        ),
    )
    return signed_in, session_id


async def _notify(
    sessions: Sessions,
    mail: SignInMail,
    signed_in: SignedIn,
    session_id: uuid.UUID,
    client: ClientInfo,
) -> None:
    """After an existing account's new session has committed."""
    await mail.notify_if_unfamiliar(
        sessions,
        signed_in.account,
        session_id,
        ip_address=client.ip_address,
        user_agent=client.user_agent,
    )


async def _issue_ticket(
    session: AsyncSession, purpose: tokens_repo.Purpose
) -> tuple[str, datetime]:
    """A ticket of this purpose for the context user, replacing their earlier ones.
    The database sets its expiry (10 minutes)."""
    ticket, ticket_hash = tokens.new_single_use_token()
    await accounts_repo.lock_own_row(session)
    await tokens_repo.retire_live(session, purpose)
    await tokens_repo.insert(session, ticket_hash, purpose, email=None)
    return ticket, await tokens_repo.expiry(session, ticket_hash)


async def _refuse_inactive(sessions: Sessions, user_id: uuid.UUID, status: str) -> None:
    """Called only once the credentials proved right, so a wrong password reveals
    nothing. A deactivated account, or one whose deletion can still be cancelled,
    gets the ticket that brings it back; any other that is not active is refused
    like a wrong password."""
    if status == "active":
        return
    if status == "deactivated":
        async with tenant_session(sessions, _context(user_id)) as session:
            ticket, expires_at = await _issue_ticket(session, tokens_repo.REACTIVATION)
        log.info("login_deactivated", user_id=str(user_id))
        raise AccountDeactivatedError(ticket, expires_at)
    if status == "deletion_requested":
        issued = None
        async with tenant_session(sessions, _context(user_id)) as session:
            deletion_at = await accounts_repo.own_deletion_at(session)
            if deletion_at is not None and deletion_at > datetime.now(UTC):
                issued = await _issue_ticket(session, tokens_repo.DELETION_CANCELLATION)
        # Raised only once the ticket is committed.
        if issued is not None and deletion_at is not None:
            log.info("login_deletion_requested", user_id=str(user_id))
            raise AccountDeletionRequestedError(*issued, deletion_at)
    log.info("login_failed")
    raise InvalidCredentialsError


async def register(
    sessions: Sessions,
    keys: SigningKeys,
    work: PasswordWork,
    *,
    email: str,
    password: str,
    display_name: str,
    client: ClientInfo,
    mailer: Mailer,
    links: AppLinks,
) -> SignedIn:
    """Create the user, their personal PKR workspace and a first session, all or
    nothing, then mail the link that verifies their email."""
    password_hash = await work.hash(password)
    user_id = uuid7()
    try:
        async with tenant_session(sessions, _context(user_id)) as session:
            await accounts_repo.insert_user(session, user_id, email, password_hash, display_name)
            await accounts_repo.insert_personal_workspace(session, uuid7(), PERSONAL_WORKSPACE_NAME)
            signed_in, session_id = await _start_session(session, keys, client)
            token = await verification.issue_email_verification(session, email)
    except IntegrityError as error:
        if db_constraint(error) == accounts_repo.EMAIL_TAKEN_CONSTRAINT:
            raise EmailTakenError from None
        raise
    await verification.send_verification(mailer, links, email, token)
    log.info("user_registered", user_id=str(user_id), session_id=str(session_id))
    return signed_in


async def login(
    sessions: Sessions,
    keys: SigningKeys,
    work: PasswordWork,
    *,
    email: str,
    password: str,
    client: ClientInfo,
    mail: SignInMail,
) -> SignedIn:
    """Check the password (a dummy check when there is no account) and start a session."""
    async with tenant_session(sessions, _context()) as session:
        found = await accounts_repo.find_login(session, email)
    password_hash = found.password_hash if found else None
    matches = await work.verify(password_hash, password)
    if found is None or password_hash is None or not matches:
        log.info("login_failed")
        raise InvalidCredentialsError
    await _refuse_inactive(sessions, found.user_id, found.status)
    new_hash = await work.hash(password) if needs_rehash(password_hash) else None
    async with tenant_session(sessions, _context(found.user_id)) as session:
        if new_hash is not None:
            await accounts_repo.replace_password_hash(session, new_hash)
        signed_in, session_id = await _start_session(session, keys, client)
    log.info("login_succeeded", user_id=str(found.user_id), session_id=str(session_id))
    await _notify(sessions, mail, signed_in, session_id, client)
    return signed_in


@dataclass(frozen=True, slots=True)
class ProviderAccount:
    """Who a provider says is signing in, from a verified ID token."""

    provider: str
    subject: str
    email: str | None
    email_verified: bool
    display_name: str


async def sign_in_with_provider(
    sessions: Sessions,
    keys: SigningKeys,
    account: ProviderAccount,
    client: ClientInfo,
    mail: SignInMail,
) -> tuple[SignedIn, bool]:
    """Sign in the user linked to the provider subject, or create one (with its
    personal workspace, the identity and the provider-verified email) when none
    is. True when the user was created.

    A verified provider email that already has an account is never merged
    silently: AccountExistsLinkRequiredError. A new account needs an email the
    provider verified. Two first sign-ins racing: the loser finds the winner's
    user on its second pass."""
    for attempt in range(2):
        async with tenant_session(sessions, _context()) as session:
            user_id = await identities_repo.owner(session, account.provider, account.subject)
        if user_id is not None:
            async with tenant_session(sessions, _context(user_id)) as session:
                profile = await accounts_repo.own_profile(session)
            if profile is not None:
                await _refuse_inactive(sessions, user_id, profile.status)
            async with tenant_session(sessions, _context(user_id)) as session:
                signed_in, session_id = await _start_session(session, keys, client)
            log.info(
                "provider_login_succeeded",
                provider=account.provider,
                user_id=str(user_id),
                session_id=str(session_id),
            )
            await _notify(sessions, mail, signed_in, session_id, client)
            return signed_in, False
        if account.email is None or not account.email_verified:
            raise ProviderEmailNotVerifiedError
        async with tenant_session(sessions, _context()) as session:
            existing = await accounts_repo.find_login(session, account.email)
        if existing is not None:
            log.info("provider_login_needs_link", provider=account.provider)
            raise AccountExistsLinkRequiredError
        user_id = uuid7()
        try:
            async with tenant_session(sessions, _context(user_id)) as session:
                await accounts_repo.insert_user(
                    session, user_id, account.email, None, account.display_name
                )
                await identities_repo.insert_identity(
                    session, uuid7(), account.provider, account.subject, account.email
                )
                await accounts_repo.mark_email_verified(session)
                await accounts_repo.insert_personal_workspace(
                    session, uuid7(), PERSONAL_WORKSPACE_NAME
                )
                signed_in, session_id = await _start_session(session, keys, client)
        except IntegrityError as error:
            constraint = db_constraint(error)
            taken = constraint in (
                accounts_repo.EMAIL_TAKEN_CONSTRAINT,
                identities_repo.IDENTITY_TAKEN_CONSTRAINT,
            )
            if not taken:
                raise
            if attempt > 0:
                if constraint == identities_repo.IDENTITY_TAKEN_CONSTRAINT:
                    # Still taken on the second pass although no active link owns it:
                    # an unlinked row (of someone else) holds the subject, and a soft
                    # unlink keeps it. Refuse the sign-in rather than fail with a 500.
                    log.info("provider_subject_unlinked_elsewhere", provider=account.provider)
                    raise InvalidCredentialsError from None
                raise
            continue
        log.info(
            "provider_user_registered",
            provider=account.provider,
            user_id=str(user_id),
            session_id=str(session_id),
        )
        await mail.welcome(account.email)
        return signed_in, True
    raise AssertionError("unreachable")  # pragma: no cover


async def _revoke_reused(sessions: Sessions, found: sessions_repo.RefreshLookup) -> None:
    """A used refresh token came back: someone holds a copy, so end the whole family."""
    if found.revoked_at is not None:
        return
    async with tenant_session(sessions, _context(found.user_id)) as session:
        await sessions_repo.revoke_family(session, found.family_id, "reuse_detected")
    log.warning(
        "refresh_token_reuse_detected",
        user_id=str(found.user_id),
        family_id=str(found.family_id),
    )


async def _lookup(sessions: Sessions, presented: bytes) -> sessions_repo.RefreshLookup | None:
    async with tenant_session(sessions, _context()) as session:
        return await sessions_repo.find_by_token_hash(session, presented)


async def _replay_or_revoke(
    sessions: Sessions,
    keys: SigningKeys,
    refresh_token: str,
    presented: bytes,
    found: sessions_repo.RefreshLookup,
) -> TokenPair:
    """A used token came back. If it was rotated moments ago and its successor is
    still current, the caller most likely lost the response (or raced itself):
    answer with the same successor and a fresh access token, changing nothing.
    Anything else is reuse and ends the whole family."""
    successor, successor_hash = tokens.successor_refresh_token(keys, refresh_token)
    async with tenant_session(sessions, _context(found.user_id)) as session:
        replay = await sessions_repo.rotated_moments_ago(
            session, found.session_id, presented, successor_hash, REFRESH_GRACE_SECONDS
        )
        profile = await accounts_repo.own_profile(session) if replay else None
    if profile is None or profile.status != "active":
        await _revoke_reused(sessions, found)
        raise InvalidRefreshTokenError
    log.info(
        "refresh_grace_replay",
        user_id=str(found.user_id),
        session_id=str(found.session_id),
    )
    return TokenPair(
        access_token=tokens.issue_access_token(
            keys, found.user_id, found.session_id, profile.token_version
        ),
        access_expires_in=int(tokens.ACCESS_TOKEN_TTL.total_seconds()),
        refresh_token=successor,
        refresh_expires_at=found.expires_at,
    )


async def refresh(
    sessions: Sessions, keys: SigningKeys, refresh_token: str, client: ClientInfo
) -> TokenPair:
    """Rotate a refresh token. A token that was already used revokes its whole
    family, however many rotations ago it was used, with one exception: within
    REFRESH_GRACE_SECONDS of its rotation, while its successor is still current, it
    gets that same successor back (see ``_replay_or_revoke``). Losing a race to
    another use of the same token goes the same way."""
    presented = tokens.refresh_token_hash(refresh_token)
    if presented is None:
        raise InvalidRefreshTokenError
    found = await _lookup(sessions, presented)
    if found is None:
        raise InvalidRefreshTokenError
    if not found.is_current:
        return await _replay_or_revoke(sessions, keys, refresh_token, presented, found)
    if found.revoked_at is not None or found.expires_at <= datetime.now(UTC):
        raise InvalidRefreshTokenError

    new_token, new_hash = tokens.successor_refresh_token(keys, refresh_token)
    async with tenant_session(sessions, _context(found.user_id)) as session:
        rotated = await sessions_repo.rotate(
            session, found.session_id, presented, new_hash, client.ip_address
        )
        profile = await accounts_repo.own_profile(session) if rotated else None
        if profile is not None and profile.status != "active":
            await sessions_repo.revoke_family(session, found.family_id, "deactivated")
    if not rotated:
        # Between the lookup and the rotation the token stopped being current.
        # If another request used it meanwhile, this is a replay or reuse.
        # Otherwise the session was revoked or expired.
        again = await _lookup(sessions, presented)
        if again is not None and not again.is_current:
            return await _replay_or_revoke(sessions, keys, refresh_token, presented, again)
        raise InvalidRefreshTokenError
    if profile is None or profile.status != "active":
        raise InvalidRefreshTokenError
    return TokenPair(
        access_token=tokens.issue_access_token(
            keys, found.user_id, found.session_id, profile.token_version
        ),
        access_expires_in=int(tokens.ACCESS_TOKEN_TTL.total_seconds()),
        refresh_token=new_token,
        refresh_expires_at=found.expires_at,
    )


async def authenticate(sessions: Sessions, keys: SigningKeys, token: str) -> AuthenticatedUser:
    """Verify an access token, then check the user is active, its token version is
    current and its session is live."""
    claims = tokens.verify_access_token(keys, token)
    async with tenant_session(sessions, _context(claims.user_id)) as session:
        profile = await accounts_repo.own_profile(session)
        live = await sessions_repo.is_live(session, claims.session_id)
    if (
        profile is None
        or profile.status != "active"
        or profile.token_version != claims.token_version
        or not live
    ):
        raise NotAuthenticatedError
    return AuthenticatedUser(user_id=claims.user_id, session_id=claims.session_id)


async def logout(sessions: Sessions, user: AuthenticatedUser) -> None:
    """Revoke the caller's current session (its whole refresh-token family)."""
    async with tenant_session(sessions, _context(user.user_id)) as session:
        await sessions_repo.revoke_session_family(session, user.session_id, "logout")
    log.info("logout", user_id=str(user.user_id), session_id=str(user.session_id))


async def list_sessions(
    sessions: Sessions, user: AuthenticatedUser
) -> list[sessions_repo.LiveSession]:
    """The caller's live sessions, the most recently used first."""
    async with tenant_session(sessions, _context(user.user_id)) as session:
        return await sessions_repo.list_live(session)


async def revoke_session(
    sessions: Sessions, user: AuthenticatedUser, session_id: uuid.UUID
) -> None:
    """Sign one of the caller's devices out (its whole family). The caller's own
    session may be revoked too, which is a logout. A removed device is not familiar
    when it signs in again."""
    reason = "logout" if session_id == user.session_id else "device_removed"
    async with tenant_session(sessions, _context(user.user_id)) as session:
        if not await sessions_repo.is_live(session, session_id):
            raise SessionNotFoundError
        await sessions_repo.revoke_session_family(session, session_id, reason)
    log.info("session_revoked", user_id=str(user.user_id), session_id=str(session_id))


async def logout_all(sessions: Sessions, user: AuthenticatedUser) -> None:
    """Revoke every session and invalidate every access token already issued."""
    async with tenant_session(sessions, _context(user.user_id)) as session:
        profile = await accounts_repo.own_profile(session)
        if profile is None:
            raise NotAuthenticatedError
        await accounts_repo.set_token_version(session, profile.token_version + 1)
        await sessions_repo.revoke_all(session, "logout_all")
    log.info("logout_all", user_id=str(user.user_id))


async def change_password(
    sessions: Sessions,
    work: PasswordWork,
    user: AuthenticatedUser,
    *,
    current_password: str,
    new_password: str,
) -> None:
    """Replace the caller's password after checking the current one, then end every
    other sign-in: all sessions but the caller's own are revoked, every access
    token already issued stops working (the caller refreshes theirs) and any live
    reset link is retired, and the user gets a security notification, all in one
    transaction. Hashing runs outside a transaction; the write checks
    the hash it verified is still the stored one, so a concurrent change wins."""
    async with tenant_session(sessions, _context(user.user_id)) as session:
        profile = await accounts_repo.own_profile(session)
        found = (
            await accounts_repo.find_login(session, profile.email)
            if profile is not None and profile.email is not None
            else None
        )
    stored = found.password_hash if found is not None and found.user_id == user.user_id else None
    # A dummy verify runs when there is no hash, so an account without a password
    # answers no faster than a wrong one.
    if not await work.verify(stored, current_password) or stored is None:
        raise WrongCurrentPasswordError
    password_hash = await work.hash(new_password)
    async with tenant_session(sessions, _context(user.user_id)) as session:
        await accounts_repo.lock_own_row(session)
        profile = await accounts_repo.own_profile(session)
        again = (
            await accounts_repo.find_login(session, profile.email)
            if profile is not None and profile.email is not None
            else None
        )
        if profile is None or profile.status != "active" or again is None:
            raise NotAuthenticatedError
        if again.password_hash != stored:
            raise WrongCurrentPasswordError
        await accounts_repo.mark_password_change(session)
        await accounts_repo.replace_password_hash(session, password_hash)
        await accounts_repo.set_token_version(session, profile.token_version + 1)
        await sessions_repo.revoke_all_but_family(session, user.session_id, "password_change")
        await tokens_repo.retire_live(session, tokens_repo.PASSWORD_RESET)
    log.info("password_changed", user_id=str(user.user_id))


async def get_own_profile(sessions: Sessions, user_id: uuid.UUID) -> OwnProfile | None:
    """The signed-in user's own profile (never the password hash)."""
    async with tenant_session(sessions, _context(user_id)) as session:
        return await accounts_repo.own_profile(session)


async def signed_in_recently(
    session: AsyncSession, user: AuthenticatedUser, within_seconds: int
) -> bool:
    """The caller signed in (password, Google or Apple) on this session at most
    ``within_seconds`` ago: the re-authentication sensitive reads ask for. Runs in
    the caller's own transaction (their user in context)."""
    return await sessions_repo.signed_in_since(session, user.session_id, within_seconds)


async def _end_every_sign_in(session: AsyncSession, profile: OwnProfile) -> None:
    """Every access token already issued stops working, every session is revoked and
    no reset link or ticket stays usable."""
    await accounts_repo.set_token_version(session, profile.token_version + 1)
    await sessions_repo.revoke_all(session, "deactivated")
    for purpose in (
        tokens_repo.PASSWORD_RESET,
        tokens_repo.REACTIVATION,
        tokens_repo.DELETION_CANCELLATION,
    ):
        await tokens_repo.retire_live(session, purpose)


async def _closable_profile(session: AsyncSession) -> OwnProfile:
    """The caller's own row, locked: active, and with nothing owed either way."""
    await accounts_repo.lock_own_row(session)
    profile = await accounts_repo.own_profile(session)
    if profile is None:
        raise NotAuthenticatedError
    if profile.status != "active":
        raise AccountNotActiveError
    if await accounts_repo.has_open_balances(session):
        raise OpenBalancesError
    return profile


def _closing_refused(error: DBAPIError) -> Exception | None:
    """The database's own refusal to close an account (migrations 0052 and 0054)."""
    message = db_message(error) or ""
    if sqlstate(error) != "23514":
        return None
    if message.startswith("open_balances"):
        return OpenBalancesError()
    if message.startswith("last_owner"):
        return OwnsActiveWorkspaceError()
    return None


async def deactivate(sessions: Sessions, user: AuthenticatedUser) -> None:
    """Deactivate the caller's own account: status ``deactivated``, every access token
    already issued stops working and every session (the current one too) is revoked.

    OpenBalancesError while they owe or are owed on an open debt, or are a party to a
    pending settlement, in any workspace; AccountNotActiveError for any status but
    ``active``. The database enforces the same rules (migration 0052), so a debt
    created between the check and the write still refuses."""
    try:
        async with tenant_session(sessions, _context(user.user_id)) as session:
            profile = await _closable_profile(session)
            await accounts_repo.set_status(session, "deactivated")
            await _end_every_sign_in(session, profile)
    except DBAPIError as error:
        refused = _closing_refused(error)
        if refused is None:
            raise
        raise refused from None
    log.info("account_deactivated", user_id=str(user.user_id))


def deletion_requested_email(to: str, deletion_at: datetime) -> EmailMessage:
    """Fixed text and a date: no link, token or name the user typed."""
    return EmailMessage(
        to=to,
        subject="Your QRZA account will be deleted",
        body=(
            "You asked for your QRZA account to be deleted.\n\n"
            f"It will be deleted on {deletion_at.astimezone(UTC):%d %B %Y at %H:%M} UTC. Until"
            " then you can keep it: sign in to QRZA and choose to cancel the deletion.\n\n"
            "If you did not ask for this, sign in now, cancel the deletion and change your"
            " password.\n"
        ),
    )


async def request_deletion(sessions: Sessions, mailer: Mailer, user: AuthenticatedUser) -> datetime:
    """Ask for the caller's own account to be deleted in 30 days; returns when. It
    ends every sign-in like ``deactivate``; signing in before then only offers to
    cancel (``cancel_deletion``). A mail says so; failing to queue it changes nothing.

    ReauthenticationRequiredError without a sign-in on this session in the last five
    minutes; OpenBalancesError and AccountNotActiveError as for ``deactivate``;
    OwnsActiveWorkspaceError while they own an active organization workspace. A
    refusal changes nothing."""
    try:
        async with tenant_session(sessions, _context(user.user_id)) as session:
            if not await signed_in_recently(session, user, DELETION_REAUTH_SECONDS):
                raise ReauthenticationRequiredError
            profile = await _closable_profile(session)
            if await accounts_repo.owns_active_organization(session):
                raise OwnsActiveWorkspaceError
            await accounts_repo.set_status(session, "deletion_requested")
            await _end_every_sign_in(session, profile)
            deletion_at = await accounts_repo.own_deletion_at(session)
    except DBAPIError as error:
        refused = _closing_refused(error)
        if refused is None:
            raise
        raise refused from None
    if deletion_at is None:  # pragma: no cover - the database stamps it with the status
        raise AssertionError("a requested deletion has a date")
    log.info("account_deletion_requested", user_id=str(user.user_id))
    if profile.email is not None:
        await verification.deliver(
            mailer, deletion_requested_email(profile.email, deletion_at), "deletion_requested"
        )
    return deletion_at


async def _redeem_ticket(
    sessions: Sessions,
    keys: SigningKeys,
    *,
    ticket: str,
    purpose: tokens_repo.Purpose,
    status: str,
    client: ClientInfo,
    mail: SignInMail,
) -> SignedIn:
    """Make an account of this status active again and start a session.
    InvalidSingleUseTokenError for an unknown, used or expired ticket, one of another
    purpose, or a user whose status has moved on."""
    ticket_hash = tokens.single_use_token_hash(ticket)
    if ticket_hash is None:
        raise InvalidSingleUseTokenError
    async with tenant_session(sessions, _context()) as session:
        user_id = await tokens_repo.find_owner(session, ticket_hash, purpose)
    if user_id is None:
        raise InvalidSingleUseTokenError
    async with tenant_session(sessions, _context(user_id)) as session:
        await accounts_repo.lock_own_row(session)
        if not await tokens_repo.redeem(session, ticket_hash, purpose):
            raise InvalidSingleUseTokenError
        profile = await accounts_repo.own_profile(session)
        if profile is None or profile.status != status:
            raise InvalidSingleUseTokenError
        if status == "deletion_requested":
            # Looked up before the lock: the 30 days may have ended since.
            deletion_at = await accounts_repo.own_deletion_at(session)
            if deletion_at is None or deletion_at <= datetime.now(UTC):
                raise InvalidSingleUseTokenError
        await accounts_repo.set_status(session, "active")
        signed_in, session_id = await _start_session(session, keys, client)
    log.info("account_restored", was=status, user_id=str(user_id), session_id=str(session_id))
    await _notify(sessions, mail, signed_in, session_id, client)
    return signed_in


async def reactivate(
    sessions: Sessions, keys: SigningKeys, *, ticket: str, client: ClientInfo, mail: SignInMail
) -> SignedIn:
    """Redeem a reactivation ticket: the account is active again and a new session
    starts. InvalidSingleUseTokenError when it cannot be redeemed."""
    return await _redeem_ticket(
        sessions,
        keys,
        ticket=ticket,
        purpose=tokens_repo.REACTIVATION,
        status="deactivated",
        client=client,
        mail=mail,
    )


async def cancel_deletion(
    sessions: Sessions, keys: SigningKeys, *, ticket: str, client: ClientInfo, mail: SignInMail
) -> SignedIn:
    """Redeem a cancellation ticket within the 30 days: the account is active again,
    otherwise unchanged, and a new session starts. InvalidSingleUseTokenError when it
    cannot be redeemed."""
    return await _redeem_ticket(
        sessions,
        keys,
        ticket=ticket,
        purpose=tokens_repo.DELETION_CANCELLATION,
        status="deletion_requested",
        client=client,
        mail=mail,
    )
