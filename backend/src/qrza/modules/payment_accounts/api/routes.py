"""Payment accounts and providers (API spec 10), under /api/v1. QRZA only shows
where to send money; it never moves money.

- ``GET /payment-providers`` -> active banks and wallets with validation hints.
- ``GET /me/payment-accounts`` -> the caller's accounts, masked (active first).
- ``POST /me/payment-accounts`` {provider_id, account_title, iban?,
  account_number?, nickname?} -> 201. Banks need a PK IBAN of that bank (mod-97
  checked): 422 invalid_iban; numbers must fit the provider: 422
  invalid_account_number; 409 duplicate_payment_account for one already active;
  409 payment_account_limit past ten; 422 invalid_provider. The first account
  becomes the default.
- ``PATCH /me/payment-accounts/{id}`` {account_title?, nickname?} with
  ``If-Match`` (the ETag, its version): 428 without it, 412 version_conflict.
- ``POST /me/payment-accounts/{id}/set-default`` and ``/deactivate`` -> 200;
  deactivated accounts are hidden from others and kept for history (409
  payment_account_deactivated for further changes).
- ``POST /me/payment-accounts/{id}/reveal`` -> full number and IBAN, only within
  five minutes of signing in on this session (403 reauthentication_required).
- ``GET /workspaces/{ws}/users/{user_id}/payment-accounts`` -> active accounts,
  masked, of someone the caller owes there or has a pending payment to (404
  not_found otherwise, whether or not the person exists).
- ``POST /workspaces/{ws}/users/{user_id}/payment-accounts/{id}/reveal`` -> the
  full number and IBAN, same rule; a Viewer gets 403 for someone else's accounts
  on both (an external participant of the group may); each reveal writes an
  audit event naming who viewed whose account.

Reveals are limited to 10 an hour per caller (429 reveal_rate_limited), answer
``Cache-Control: no-store`` and are never logged; numbers are never put in errors
or logs. Every answer here is ``private, no-store``.
"""

import re
import uuid
from typing import Annotated

from fastapi import APIRouter, Header, Request, Response, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.errors import ApiError
from qrza.core.rate_limit import RateRule, enforce
from qrza.core.refusals import note_hidden_refusal
from qrza.modules.auth.public import CurrentUser
from qrza.modules.groups.public import ParticipantSession
from qrza.modules.payment_accounts.api.schemas import (
    AccountProviderResponse,
    AddPaymentAccountRequest,
    ChangePaymentAccountRequest,
    PaymentAccountListResponse,
    PaymentAccountResponse,
    ProviderListResponse,
    ProviderResponse,
    RevealedAccountResponse,
)
from qrza.modules.payment_accounts.domain.errors import (
    PaymentAccountError,
    PaymentAccountsHiddenError,
)
from qrza.modules.payment_accounts.domain.model import (
    AccountChanges,
    NewPaymentAccount,
    PaymentAccount,
    Revealed,
)
from qrza.modules.payment_accounts.service import accounts
from qrza.modules.payment_accounts.service.crypto import PaymentCipher

router = APIRouter(tags=["payment-accounts"])

NO_STORE = "private, no-store"
HOUR = 3600
REVEALS_PER_HOUR = 10
ADDS_PER_HOUR = 20
CHANGES_PER_MINUTE = 30

IfMatch = Annotated[str | None, Header(alias="If-Match")]
# If-Match compares strongly: a weak tag (W/"1") never matches.
_ETAG = re.compile(r'"([1-9][0-9]{0,8})"')


def _sessions(request: Request) -> async_sessionmaker[AsyncSession]:
    factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    return factory


def _cipher(request: Request) -> PaymentCipher:
    cipher: PaymentCipher = request.app.state.payment_cipher
    return cipher


async def _limit(request: Request, scope: str, user_id: uuid.UUID, limit: int, window: int) -> None:
    redis: Redis = request.app.state.redis
    await enforce(redis, [RateRule(scope, str(user_id), limit, window)])


async def _limit_reveals(request: Request, user_id: uuid.UUID) -> None:
    """Ten reveals an hour per caller, own and others' together; past that the
    429 says so with its own code (API spec 1.5)."""
    try:
        await _limit(request, "payment_account_reveal:user", user_id, REVEALS_PER_HOUR, HOUR)
    except ApiError as error:
        if error.status != status.HTTP_429_TOO_MANY_REQUESTS:
            raise
        raise ApiError(
            429,
            "reveal_rate_limited",
            "Too many account reveals; try again later.",
            headers=error.headers,
        ) from None


def _error(error: PaymentAccountError) -> ApiError:
    return ApiError(error.status, error.code, str(error))


def _account(found: PaymentAccount) -> PaymentAccountResponse:
    return PaymentAccountResponse(
        id=found.id,
        user_id=found.user_id,
        provider=AccountProviderResponse(
            id=found.provider_id,
            code=found.provider_code,
            name=found.provider_name,
            kind=found.provider_kind,
        ),
        account_type=found.account_type,
        account_title=found.account_title,
        masked_number=f"•••• {found.last4}",
        last4=found.last4,
        has_iban=found.has_iban,
        nickname=found.nickname,
        is_default=found.is_default,
        status=found.status,
        version=found.version,
        created_at=found.created_at,
        updated_at=found.updated_at,
    )


def _one(response: Response, found: PaymentAccount) -> PaymentAccountResponse:
    response.headers["Cache-Control"] = NO_STORE
    response.headers["ETag"] = f'"{found.version}"'
    return _account(found)


def _revealed(response: Response, found: Revealed) -> RevealedAccountResponse:
    response.headers["Cache-Control"] = NO_STORE
    return RevealedAccountResponse(
        id=found.id, account_number=found.account_number, iban=found.iban
    )


def _expected_version(if_match: str | None) -> int:
    if if_match is None:
        raise ApiError(428, "precondition_required", "send If-Match with the account's ETag")
    match = _ETAG.fullmatch(if_match.strip())
    if match is None:
        raise ApiError(412, "version_conflict", "If-Match does not name a version of this account")
    return int(match.group(1))


@router.get("/payment-providers", response_model=ProviderListResponse)
async def list_providers(
    user: CurrentUser, request: Request, response: Response
) -> ProviderListResponse:
    found = await accounts.list_providers(_sessions(request), user.user_id)
    response.headers["Cache-Control"] = NO_STORE
    return ProviderListResponse(
        items=[
            ProviderResponse(
                id=p.id,
                code=p.code,
                name=p.name,
                kind=p.kind,
                logo_key=p.logo_key,
                account_number_pattern=p.account_number_pattern,
                iban_supported=p.iban_supported,
            )
            for p in found
        ]
    )


@router.get("/me/payment-accounts", response_model=PaymentAccountListResponse)
async def list_own(
    user: CurrentUser, request: Request, response: Response
) -> PaymentAccountListResponse:
    found = await accounts.list_own(_sessions(request), user.user_id)
    response.headers["Cache-Control"] = NO_STORE
    return PaymentAccountListResponse(items=[_account(a) for a in found])


@router.post(
    "/me/payment-accounts",
    status_code=status.HTTP_201_CREATED,
    response_model=PaymentAccountResponse,
)
async def add_account(
    body: AddPaymentAccountRequest, user: CurrentUser, request: Request, response: Response
) -> PaymentAccountResponse:
    await _limit(request, "payment_account_add:user", user.user_id, ADDS_PER_HOUR, HOUR)
    new = NewPaymentAccount(
        provider_id=body.provider_id,
        account_title=body.account_title,
        account_number=body.account_number,
        iban=body.iban,
        nickname=body.nickname,
    )
    try:
        created = await accounts.add(_sessions(request), _cipher(request), user.user_id, new)
    except PaymentAccountError as error:
        raise _error(error) from None
    return _one(response, created)


@router.patch("/me/payment-accounts/{account_id}", response_model=PaymentAccountResponse)
async def change_account(
    *,
    account_id: uuid.UUID,
    body: ChangePaymentAccountRequest,
    user: CurrentUser,
    request: Request,
    response: Response,
    if_match: IfMatch = None,
) -> PaymentAccountResponse:
    await _limit(request, "payment_account_change:user", user.user_id, CHANGES_PER_MINUTE, 60)
    expected = _expected_version(if_match)
    changes = AccountChanges(
        account_title=body.account_title,
        nickname=body.nickname,
        nickname_given="nickname" in body.model_fields_set,
    )
    try:
        changed = await accounts.change(
            _sessions(request), user.user_id, account_id, expected, changes
        )
    except PaymentAccountError as error:
        raise _error(error) from None
    return _one(response, changed)


@router.post("/me/payment-accounts/{account_id}/set-default", response_model=PaymentAccountResponse)
async def set_default(
    account_id: uuid.UUID, user: CurrentUser, request: Request, response: Response
) -> PaymentAccountResponse:
    await _limit(request, "payment_account_change:user", user.user_id, CHANGES_PER_MINUTE, 60)
    try:
        found = await accounts.set_default(_sessions(request), user.user_id, account_id)
    except PaymentAccountError as error:
        raise _error(error) from None
    return _one(response, found)


@router.post("/me/payment-accounts/{account_id}/deactivate", response_model=PaymentAccountResponse)
async def deactivate(
    account_id: uuid.UUID, user: CurrentUser, request: Request, response: Response
) -> PaymentAccountResponse:
    await _limit(request, "payment_account_change:user", user.user_id, CHANGES_PER_MINUTE, 60)
    try:
        found = await accounts.deactivate(_sessions(request), user.user_id, account_id)
    except PaymentAccountError as error:
        raise _error(error) from None
    return _one(response, found)


@router.post("/me/payment-accounts/{account_id}/reveal", response_model=RevealedAccountResponse)
async def reveal_own(
    account_id: uuid.UUID, user: CurrentUser, request: Request, response: Response
) -> RevealedAccountResponse:
    await _limit_reveals(request, user.user_id)
    try:
        found = await accounts.reveal_own(_sessions(request), _cipher(request), user, account_id)
    except PaymentAccountError as error:
        raise _error(error) from None
    return _revealed(response, found)


@router.get(
    "/workspaces/{workspace_id}/users/{user_id}/payment-accounts",
    response_model=PaymentAccountListResponse,
)
async def list_of(
    user_id: uuid.UUID, scope: ParticipantSession, response: Response
) -> PaymentAccountListResponse:
    try:
        found = await accounts.list_of(scope, user_id)
    except PaymentAccountError as error:
        raise _error(error) from None
    response.headers["Cache-Control"] = NO_STORE
    return PaymentAccountListResponse(items=[_account(a) for a in found])


@router.post(
    "/workspaces/{workspace_id}/users/{user_id}/payment-accounts/{account_id}/reveal",
    response_model=RevealedAccountResponse,
)
async def reveal_of(
    user_id: uuid.UUID,
    account_id: uuid.UUID,
    scope: ParticipantSession,
    request: Request,
    response: Response,
) -> RevealedAccountResponse:
    await _limit_reveals(request, scope.user_id)
    try:
        found = await accounts.reveal_of(scope, _cipher(request), user_id, account_id)
    except PaymentAccountError as error:
        if isinstance(error, PaymentAccountsHiddenError):
            note_hidden_refusal(request)  # answered as 404, still a refusal to record
        raise _error(error) from None
    return _revealed(response, found)
