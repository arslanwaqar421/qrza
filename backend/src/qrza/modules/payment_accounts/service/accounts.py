"""The signed-in user's own payment accounts, and those of someone they owe.

Own accounts run in a transaction with only the user in context (no workspace);
someone else's run in the workspace scope, where row-level security admits only
active accounts of a person the caller owes or has a pending payment to.
"""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict

from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.db import TenantContext, db_constraint, tenant_session
from qrza.core.ids import uuid7
from qrza.core.logging import get_logger
from qrza.modules.audit.public import record_payment_account_reveal
from qrza.modules.auth.public import AuthenticatedUser, signed_in_recently
from qrza.modules.payment_accounts.domain.errors import (
    DuplicatePaymentAccountError,
    InvalidAccountNumberError,
    InvalidIbanError,
    InvalidProviderError,
    PaymentAccountDeactivatedError,
    PaymentAccountForbiddenError,
    PaymentAccountLimitError,
    PaymentAccountNotFoundError,
    PaymentAccountsHiddenError,
    PaymentAccountUnavailableError,
    ReauthenticationRequiredError,
    VersionConflictError,
)
from qrza.modules.payment_accounts.domain.model import (
    ACCOUNT_TYPES,
    ACTIVE,
    BANK,
    MAX_ACTIVE_ACCOUNTS,
    REAUTH_SECONDS,
    AccountChanges,
    NewPaymentAccount,
    PaymentAccount,
    Provider,
    Revealed,
)
from qrza.modules.payment_accounts.domain.validation import (
    iban_account_digits,
    normalize_account_number,
    normalize_mobile_number,
    normalize_pk_iban,
    same_account,
)
from qrza.modules.payment_accounts.repo import accounts as repo
from qrza.modules.payment_accounts.repo import providers as providers_repo
from qrza.modules.payment_accounts.service.crypto import (
    IBAN,
    NUMBER,
    PaymentCipher,
    UndecryptableError,
)
from qrza.modules.tenancy.public import WorkspaceScope

Sessions = async_sessionmaker[AsyncSession]
log = get_logger(__name__)
# Who may see and reveal the accounts of someone they owe (API spec 3, matrix):
# everyone but a Viewer, an external participant of the group included.
OTHERS_ROLES = ("owner", "admin", "member", "external")


def _account(row: repo.AccountRow) -> PaymentAccount:
    return PaymentAccount(**asdict(row))


def _provider(row: providers_repo.ProviderRow) -> Provider:
    return Provider(**asdict(row))


@asynccontextmanager
async def _own(sessions: Sessions, user_id: uuid.UUID) -> AsyncIterator[AsyncSession]:
    async with tenant_session(sessions, TenantContext(user_id=user_id)) as session:
        yield session


async def list_providers(sessions: Sessions, user_id: uuid.UUID) -> list[Provider]:
    async with _own(sessions, user_id) as session:
        return [_provider(p) for p in await providers_repo.list_active(session)]


async def list_own(sessions: Sessions, user_id: uuid.UUID) -> list[PaymentAccount]:
    """Every account of the caller, active ones first, the default first of all."""
    async with _own(sessions, user_id) as session:
        return [_account(a) for a in await repo.list_for(session, user_id, active_only=False)]


def _seal(
    cipher: PaymentCipher,
    user_id: uuid.UUID,
    account_id: uuid.UUID,
    provider: Provider,
    new: NewPaymentAccount,
) -> repo.Sealed:
    """Validate and encrypt the number (and IBAN for a bank); never keeps plaintext."""
    if provider.kind == BANK:
        if new.iban is None or provider.iban_bank_code is None:
            raise InvalidIbanError
        iban = normalize_pk_iban(new.iban, provider.iban_bank_code)
        if iban is None:
            raise InvalidIbanError
        if new.account_number is None:
            number = iban_account_digits(iban)
        else:
            given = normalize_account_number(new.account_number, provider.account_number_pattern)
            # The number typed must be the account the IBAN names, or a payer could
            # be shown one account's number under another account's IBAN.
            if given is None or not same_account(given, iban):
                raise InvalidAccountNumberError
            number = given
        identity = iban
    else:
        if new.iban is not None:
            raise InvalidIbanError("wallet accounts take no IBAN")
        mobile = (
            normalize_mobile_number(new.account_number) if new.account_number is not None else None
        )
        if mobile is None:
            raise InvalidAccountNumberError
        number, iban, identity = mobile, None, mobile
    sealed_iban = (
        cipher.encrypt(iban, owner=user_id, account_id=account_id, field=IBAN) if iban else None
    )
    return repo.Sealed(
        account_number_ct=cipher.encrypt(
            number, owner=user_id, account_id=account_id, field=NUMBER
        ),
        iban_ct=sealed_iban,
        key_id=cipher.key_id,
        last4=number[-4:],
        blind_index=cipher.blind_index(user_id, provider.id, identity),
    )


async def add(
    sessions: Sessions, cipher: PaymentCipher, user_id: uuid.UUID, new: NewPaymentAccount
) -> PaymentAccount:
    """A new active account; the first one becomes the default."""
    async with _own(sessions, user_id) as session:
        row = await providers_repo.get(session, new.provider_id)
        if row is None or not row.active:
            raise InvalidProviderError
        provider = _provider(row)
        account_id = uuid7()
        sealed = _seal(cipher, user_id, account_id, provider, new)
        await repo.lock_owner(session, user_id)
        active = await repo.count_active(session, user_id)
        if active >= MAX_ACTIVE_ACCOUNTS:
            raise PaymentAccountLimitError
        try:
            async with session.begin_nested():
                await repo.insert(
                    session,
                    account_id=account_id,
                    user_id=user_id,
                    provider_id=provider.id,
                    account_type=ACCOUNT_TYPES[provider.kind],
                    account_title=new.account_title,
                    nickname=new.nickname,
                    sealed=sealed,
                    is_default=active == 0,
                )
        except IntegrityError as error:
            if db_constraint(error) == repo.UNIQUE_NUMBER:
                raise DuplicatePaymentAccountError from None
            raise
        found = await repo.get(session, user_id, account_id)
        if found is None:  # pragma: no cover - the caller's own row, just written
            raise PaymentAccountNotFoundError
        return _account(found)


async def _owned(
    session: AsyncSession, user_id: uuid.UUID, account_id: uuid.UUID
) -> PaymentAccount:
    found = await repo.get(session, user_id, account_id, lock=True)
    if found is None:
        raise PaymentAccountNotFoundError
    return _account(found)


async def change(
    sessions: Sessions,
    user_id: uuid.UUID,
    account_id: uuid.UUID,
    expected_version: int,
    changes: AccountChanges,
) -> PaymentAccount:
    """Title and nickname, if the caller read the latest version; a different
    number is a new account."""
    async with _own(sessions, user_id) as session:
        current = await _owned(session, user_id, account_id)
        if current.status != ACTIVE:
            raise PaymentAccountDeactivatedError
        if current.version != expected_version:
            raise VersionConflictError
        columns: dict[str, str | None] = {}
        if changes.account_title is not None and changes.account_title != current.account_title:
            columns["account_title"] = changes.account_title
        if changes.nickname_given and changes.nickname != current.nickname:
            columns["nickname"] = changes.nickname
        if columns and not await repo.update(
            session, user_id, account_id, expected_version, columns
        ):  # pragma: no cover - the row is locked above
            raise VersionConflictError
        return await _owned(session, user_id, account_id)


async def set_default(
    sessions: Sessions, user_id: uuid.UUID, account_id: uuid.UUID
) -> PaymentAccount:
    async with _own(sessions, user_id) as session:
        await repo.lock_owner(session, user_id)
        current = await _owned(session, user_id, account_id)
        if current.status != ACTIVE:
            raise PaymentAccountDeactivatedError
        if not current.is_default:
            await repo.clear_default(session, user_id)
            await repo.make_default(session, user_id, account_id)
        return await _owned(session, user_id, account_id)


async def deactivate(
    sessions: Sessions, user_id: uuid.UUID, account_id: uuid.UUID
) -> PaymentAccount:
    """Hidden from others from now on, kept for history; the newest other active
    account becomes the default if this one was. Deactivating again changes nothing."""
    async with _own(sessions, user_id) as session:
        await repo.lock_owner(session, user_id)
        current = await _owned(session, user_id, account_id)
        if current.status == ACTIVE:
            await repo.deactivate(session, user_id, account_id)
            if current.is_default:
                successor = await repo.newest_active(session, user_id)
                if successor is not None:
                    await repo.make_default(session, user_id, successor)
        return await _owned(session, user_id, account_id)


def _open(
    cipher: PaymentCipher, owner: uuid.UUID, account_id: uuid.UUID, sealed: repo.Secret
) -> Revealed:
    try:
        number = cipher.decrypt(
            sealed.account_number_ct,
            owner=owner,
            account_id=account_id,
            field=NUMBER,
            key_id=sealed.key_id,
        )
        iban = (
            cipher.decrypt(
                sealed.iban_ct, owner=owner, account_id=account_id, field=IBAN, key_id=sealed.key_id
            )
            if sealed.iban_ct is not None
            else None
        )
    except UndecryptableError:
        log.error(
            "payment_account_undecryptable",
            payment_account_id=str(account_id),
            key_id=sealed.key_id,
            current_key_id=cipher.key_id,
        )
        raise PaymentAccountUnavailableError from None
    return Revealed(id=account_id, account_number=number, iban=iban)


async def reveal_own(
    sessions: Sessions, cipher: PaymentCipher, user: AuthenticatedUser, account_id: uuid.UUID
) -> Revealed:
    """The full number and IBAN for their owner, who signed in in the last five minutes."""
    async with _own(sessions, user.user_id) as session:
        if not await signed_in_recently(session, user, REAUTH_SECONDS):
            raise ReauthenticationRequiredError
        sealed = await repo.secret(session, user.user_id, account_id, active_only=False)
        if sealed is None:
            raise PaymentAccountNotFoundError
        return _open(cipher, user.user_id, account_id, sealed)


async def _visible(scope: WorkspaceScope, user_id: uuid.UUID) -> None:
    if user_id != scope.user_id and not await repo.may_view(scope.session, user_id):
        raise PaymentAccountsHiddenError


async def list_of(scope: WorkspaceScope, user_id: uuid.UUID) -> list[PaymentAccount]:
    """Active accounts, masked, of someone the caller owes (or themselves); never
    someone else's for a Viewer."""
    if user_id != scope.user_id and scope.role not in OTHERS_ROLES:
        raise PaymentAccountForbiddenError
    await _visible(scope, user_id)
    return [_account(a) for a in await repo.list_for(scope.session, user_id, active_only=True)]


async def reveal_of(
    scope: WorkspaceScope, cipher: PaymentCipher, user_id: uuid.UUID, account_id: uuid.UUID
) -> Revealed:
    """The full number of an active account of someone the caller owes, never for a
    Viewer; audited in the same transaction, naming who viewed whose account."""
    if scope.role not in OTHERS_ROLES:
        raise PaymentAccountForbiddenError
    if user_id == scope.user_id:
        raise PaymentAccountNotFoundError  # their own: /me/payment-accounts/{id}/reveal
    await _visible(scope, user_id)
    sealed = await repo.secret(scope.session, user_id, account_id, active_only=True)
    if sealed is None:
        raise PaymentAccountNotFoundError
    revealed = _open(cipher, user_id, account_id, sealed)
    try:
        await record_payment_account_reveal(scope, account_id, user_id, sealed.last4)
    except DBAPIError:  # pragma: no cover - the policy admits what was just read
        raise PaymentAccountNotFoundError from None
    return revealed
