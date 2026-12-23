"""Email verification and password reset.

Both send a link with a single-use token by mail. A mail is handed to the mailer
only after the transaction that stored its token has committed, so no link ever
names a token the database does not have. A failure to hand a mail over is
logged (never with its content) and does not fail the request: the user can ask
again.

Redeeming finds the token's user first (``tokens_repo.find_owner``, no context),
then redeems it with that user in context; only the redeeming UPDATE decides, so
one token works once however many requests race for it.
"""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.db import TenantContext, tenant_session
from qrza.core.logging import get_logger
from qrza.core.mail import AppLinks, EmailMessage, Mailer
from qrza.modules.auth.domain.emails import password_reset_email, verification_email
from qrza.modules.auth.domain.errors import InvalidSingleUseTokenError
from qrza.modules.auth.repo import accounts as accounts_repo
from qrza.modules.auth.repo import sessions as sessions_repo
from qrza.modules.auth.repo import tokens as tokens_repo
from qrza.modules.auth.service import tokens
from qrza.modules.auth.service.breached import BreachedPasswords
from qrza.modules.auth.service.passwords import PasswordWork

Sessions = async_sessionmaker[AsyncSession]

log = get_logger(__name__)


def _context(user_id: uuid.UUID | None = None) -> TenantContext:
    return TenantContext(user_id=user_id)


async def deliver(mailer: Mailer, message: EmailMessage, kind: str) -> None:
    """Hand a committed message to the mailer; log, never raise, if that fails."""
    try:
        await mailer.send(message)
    except Exception as error:  # any failure: the user can ask again
        log.error("email_enqueue_failed", kind=kind, error=type(error).__name__)


async def issue_email_verification(session: AsyncSession, email: str) -> str:
    """A verification token for the context user's email, replacing any earlier one.

    Runs in the caller's transaction; send the mail only after it commits.
    """
    token, token_hash = tokens.new_single_use_token()
    # Concurrent issues for one user take turns, so only one token stays live.
    await accounts_repo.lock_own_row(session)
    await tokens_repo.retire_live(session, tokens_repo.EMAIL_VERIFICATION)
    await tokens_repo.insert(session, token_hash, tokens_repo.EMAIL_VERIFICATION, email=email)
    return token


async def send_verification(mailer: Mailer, links: AppLinks, email: str, token: str) -> None:
    await deliver(mailer, verification_email(email, links.verify_email(token)), "verification")


async def resend_verification(
    sessions: Sessions, mailer: Mailer, links: AppLinks, user_id: uuid.UUID
) -> None:
    """A new verification mail, unless the email is already verified (then nothing)."""
    async with tenant_session(sessions, _context(user_id)) as session:
        # Before reading the profile, so a concurrent verify or resend is seen.
        await accounts_repo.lock_own_row(session)
        profile = await accounts_repo.own_profile(session)
        if profile is None or profile.email is None or profile.email_verified_at is not None:
            return
        email = profile.email
        token = await issue_email_verification(session, email)
    await send_verification(mailer, links, email, token)
    log.info("email_verification_sent", user_id=str(user_id))


async def _owner(sessions: Sessions, token_hash: bytes, purpose: tokens_repo.Purpose) -> uuid.UUID:
    async with tenant_session(sessions, _context()) as session:
        owner = await tokens_repo.find_owner(session, token_hash, purpose)
    if owner is None:
        raise InvalidSingleUseTokenError
    return owner


def _hash(token: str) -> bytes:
    token_hash = tokens.single_use_token_hash(token)
    if token_hash is None:
        raise InvalidSingleUseTokenError
    return token_hash


async def verify_email(sessions: Sessions, token: str) -> None:
    """Redeem a verification token and mark its user's email verified."""
    token_hash = _hash(token)
    user_id = await _owner(sessions, token_hash, tokens_repo.EMAIL_VERIFICATION)
    async with tenant_session(sessions, _context(user_id)) as session:
        if not await tokens_repo.redeem(session, token_hash, tokens_repo.EMAIL_VERIFICATION):
            raise InvalidSingleUseTokenError
        profile = await accounts_repo.own_profile(session)
        if profile is not None and profile.email_verified_at is None:
            await accounts_repo.mark_email_verified(session)
    log.info("email_verified", user_id=str(user_id))


async def request_password_reset(
    sessions: Sessions, mailer: Mailer, links: AppLinks, email: str
) -> None:
    """Mail a reset link if the email belongs to an active account with a password;
    otherwise do nothing. The caller answers the same either way."""
    async with tenant_session(sessions, _context()) as session:
        found = await accounts_repo.find_login(session, email)
    if found is None or found.password_hash is None or found.status != "active":
        log.info("password_reset_not_sent")
        return
    token, token_hash = tokens.new_single_use_token()
    async with tenant_session(sessions, _context(found.user_id)) as session:
        # Concurrent requests for one user take turns, so only one token stays live.
        await accounts_repo.lock_own_row(session)
        profile = await accounts_repo.own_profile(session)
        if profile is None or profile.email is None:
            return
        to = profile.email
        await tokens_repo.retire_live(session, tokens_repo.PASSWORD_RESET)
        await tokens_repo.insert(session, token_hash, tokens_repo.PASSWORD_RESET, email=to)
    await deliver(mailer, password_reset_email(to, links.reset_password(token)), "password_reset")
    log.info("password_reset_sent", user_id=str(found.user_id))


async def reset_password(
    sessions: Sessions,
    work: PasswordWork,
    breaches: BreachedPasswords,
    *,
    token: str,
    new_password: str,
) -> None:
    """Redeem a reset token, set the new password, and sign the user out everywhere:
    every session is revoked and every access token already issued stops working.

    A breached new password is refused before the token is redeemed, so the link
    still works with another one."""
    token_hash = _hash(token)
    user_id = await _owner(sessions, token_hash, tokens_repo.PASSWORD_RESET)
    # Only for a live token, so an invalid one costs no outbound lookup or hashing.
    await breaches.check(new_password)
    password_hash = await work.hash(new_password)
    async with tenant_session(sessions, _context(user_id)) as session:
        if not await tokens_repo.redeem(session, token_hash, tokens_repo.PASSWORD_RESET):
            raise InvalidSingleUseTokenError
        profile = await accounts_repo.own_profile(session)
        if profile is None or profile.status != "active":
            raise InvalidSingleUseTokenError
        await tokens_repo.retire_live(session, tokens_repo.PASSWORD_RESET)
        await accounts_repo.replace_password_hash(session, password_hash)
        await accounts_repo.set_token_version(session, profile.token_version + 1)
        await sessions_repo.revoke_all(session, "password_change")
    log.info("password_reset", user_id=str(user_id))
