"""The caller's debts and balances, one debt in full, and the Owner's write-off
(API spec 9.1).

Reads run on the caller's session, so row-level security decides what is seen.
The list and the balances keep to debts where the caller is a party; one debt
also shows to anyone who reads its group (Owners and Admins with oversight
included). A write-off never uses oversight: the Owner must see the debt as a
participant of its group or a party to it, and never writes off a debt they
owe (that would cancel money owed to someone else without their consent).
"""

import uuid
from dataclasses import asdict
from decimal import Decimal

from sqlalchemy.exc import DBAPIError

from qrza.core.db import db_message, sqlstate
from qrza.core.money import (
    CurrencyMismatchError,
    Money,
    MoneyError,
    currency_exponent,
    scaled_integer,
)
from qrza.core.paging import cursor_page, read_cursor
from qrza.modules.debts.domain.errors import (
    DebtError,
    DebtNotFoundError,
    DebtNotOpenError,
    GroupArchivedError,
    PendingSettlementsError,
    WriteOffForbiddenError,
)
from qrza.modules.debts.domain.views import (
    DebtDetail,
    DebtFilter,
    DebtView,
    LedgerEntry,
    MyBalances,
    Person,
    PersonNet,
    SettlementLine,
)
from qrza.modules.debts.repo import debts as repo
from qrza.modules.groups.public import oversight_reading
from qrza.modules.tenancy.public import WorkspaceScope, get_workspace


def _units(value: Decimal, currency: str) -> int:
    units = scaled_integer(value, currency_exponent(currency))
    if units is None:  # numeric(18, 2) in a supported currency is always whole
        raise MoneyError("a stored amount has more decimals than its currency")
    return units


def _money(value: Decimal, currency: str) -> Money:
    return Money(_units(value, currency), currency)


def _view(r: repo.DebtRow) -> DebtView:
    return DebtView(
        id=r.id,
        group_id=r.group_id,
        expense_id=r.expense_id,
        expense_title=r.expense_title,
        debtor=Person(r.debtor_user_id, r.debtor_name, r.debtor_avatar_id),
        creditor=Person(r.creditor_user_id, r.creditor_name, r.creditor_avatar_id),
        original=_money(r.original_amount, r.currency),
        current=_money(r.current_amount, r.currency),
        outstanding=_money(r.outstanding_amount, r.currency),
        status=r.status,
        created_at=r.created_at,
        settled_at=r.settled_at,
    )


async def list_my_debts(
    scope: WorkspaceScope, filters: DebtFilter, limit: int, cursor: str | None = None
) -> tuple[list[DebtView], str | None]:
    """A page of the caller's own debts, newest first, and the next page's
    cursor. A cursor this list did not give out is a 400."""
    after = read_cursor(cursor, repo.LIST_KEY)
    rows = await repo.list_mine(scope.session, asdict(filters), limit, after)
    page, following = cursor_page(rows, limit, repo.list_key)
    return [_view(r) for r in page], following


async def _detail(scope: WorkspaceScope, debt_id: uuid.UUID) -> DebtDetail:
    row = await repo.get(scope.session, debt_id)
    if row is None:
        raise DebtNotFoundError()
    entries = await repo.entries(scope.session, debt_id)
    payments = await repo.settlements(scope.session, debt_id)
    return DebtDetail(
        debt=_view(row),
        entries=[
            LedgerEntry(
                e.entry_type,
                _units(e.amount, row.currency),
                _money(e.outstanding_after, row.currency),
                e.settlement_id,
                e.actor_user_id,
                e.created_at,
            )
            for e in entries
        ],
        settlements=[
            SettlementLine(s.id, _money(s.amount, s.currency), s.method, s.status, s.created_at)
            for s in payments
        ],
    )


async def get_debt(
    scope: WorkspaceScope, debt_id: uuid.UUID, *, oversight: bool = False
) -> DebtDetail:
    async with oversight_reading(scope, oversight) as read:
        detail = await _detail(scope, debt_id)
        read.about(detail.debt.group_id, "debt", debt_id)
    return detail


async def my_balances(scope: WorkspaceScope) -> MyBalances:
    """What others owe the caller and what the caller owes, in the workspace
    currency, with the caller's net with each person across groups. The per-person
    net is for display; paying still settles specific debts."""
    workspace = await get_workspace(scope)
    currency = workspace.base_currency
    rows = await repo.my_totals(scope.session)
    if any(r.currency != currency for r in rows):
        # Every debt is in the workspace currency (it is locked once money moves);
        # a stray one would be dropped from the totals, so refuse instead.
        raise CurrencyMismatchError("a debt is not in the workspace currency")
    people = [
        PersonNet(Person(r.user_id, r.display_name, r.avatar_id), _units(r.net, currency))
        for r in rows
    ]
    owed = sum(p.net for p in people if p.net > 0)
    owing = -sum(p.net for p in people if p.net < 0)
    return MyBalances(
        currency=currency,
        owed_to_me=Money(owed, currency),
        i_owe=Money(owing, currency),
        people=[p for p in people if p.net != 0],
    )


# Our own trigger messages (migration 0005), matched exactly.
_CHECK_MESSAGES: dict[str, type[DebtError]] = {
    "pending_settlements_exist": PendingSettlementsError,
    "the debt is closed": DebtNotOpenError,
    "the group is archived": GroupArchivedError,
}
_FORBIDDEN_MESSAGE = "only the owner writes off, and only the whole balance"
# insufficient_privilege: only row-level security refusing the caller's own write
# (migration 0013: the Owner does not write off a debt they owe).
_RLS_PREFIX = "new row violates row-level security policy"
_OWN_DEBT_MESSAGE = "you cannot write off a debt you owe"


async def write_off(scope: WorkspaceScope, debt_id: uuid.UUID) -> DebtDetail:
    """The Owner closes a debt for its whole outstanding amount, for example so
    someone can leave a group. Refused while a payment on it is pending."""
    session = scope.session
    # Look the debt up first, so a debt out of sight reads as missing to everyone.
    row = await repo.get(session, debt_id)
    if row is None:
        raise DebtNotFoundError()
    if scope.role != "owner":
        raise WriteOffForbiddenError()
    if scope.user_id == row.debtor_user_id:
        raise WriteOffForbiddenError(_OWN_DEBT_MESSAGE)
    if row.status not in ("open", "partially_settled"):
        raise DebtNotOpenError()
    try:
        async with session.begin_nested():
            await repo.write_off(session, debt_id, row.outstanding_amount)
    except DBAPIError as error:
        state, message = sqlstate(error), db_message(error) or ""
        if state == "23514" and message in _CHECK_MESSAGES:
            raise _CHECK_MESSAGES[message]() from error
        if state == "42501" and message == _FORBIDDEN_MESSAGE:
            # The balance moved (a payment completed) since it was read.
            raise DebtNotOpenError("the debt changed; reload it and try again") from error
        if state == "42501" and message.startswith(_RLS_PREFIX):
            raise WriteOffForbiddenError(_OWN_DEBT_MESSAGE) from error
        if state == "P0002":
            raise DebtNotFoundError() from error
        raise
    return await _detail(scope, debt_id)
