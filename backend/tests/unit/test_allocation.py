import time
import uuid

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from qrza.core.money import MAX_EXPENSE_PEOPLE, CurrencyMismatchError, Money
from qrza.modules.debts.domain.allocation import AllocationError, Debt, allocate_debts
from qrza.modules.expenses.domain.splits import Participant, SplitMethod, calculate_shares
from tests.unit.strategies import partition

ALI, SARA, BILAL, DANIA = (uuid.UUID(int=i) for i in (1, 2, 3, 4))


def pkr(value: str) -> Money:
    return Money.from_decimal(value, "PKR")


def triples(debts: list[Debt]) -> list[tuple[uuid.UUID, uuid.UUID, str]]:
    return [(d.debtor, d.creditor, str(d.amount.to_decimal())) for d in debts]


def test_worked_example_dinner() -> None:
    """Rs. 6,000, Ali paid 4,000, Sara 2,000, split three ways (test_ledger_rls.dinner)."""
    debts = allocate_debts(
        {ALI: pkr("4000.00"), SARA: pkr("2000.00")},
        {ALI: pkr("2000.00"), SARA: pkr("2000.00"), BILAL: pkr("2000.00")},
    )
    assert triples(debts) == [(BILAL, ALI, "2000.00")]


def test_lunch_split_from_equal_shares() -> None:
    """Rs. 100 paid by Ali, split equally (test_ledger_rls.lunch)."""
    shares = calculate_shares(
        pkr("100.00"),
        SplitMethod.EQUAL,
        [Participant(ALI), Participant(SARA), Participant(BILAL)],
    )
    debts = allocate_debts({ALI: pkr("100.00")}, {s.user_id: s.amount for s in shares})
    assert triples(debts) == [(SARA, ALI, "33.33"), (BILAL, ALI, "33.33")]


def test_multi_payer_net_first_is_proportional_to_creditor_nets() -> None:
    # Nets: Ali +600, Sara +200, Bilal -400, Dania -400. Each debtor pays 3:1.
    debts = allocate_debts(
        {ALI: pkr("1000.00"), SARA: pkr("600.00")},
        {person: pkr("400.00") for person in (ALI, SARA, BILAL, DANIA)},
    )
    assert triples(debts) == [
        (BILAL, ALI, "300.00"),
        (BILAL, SARA, "100.00"),
        (DANIA, ALI, "300.00"),
        (DANIA, SARA, "100.00"),
    ]


def test_rounding_is_reconciled_so_creditors_receive_their_net_exactly() -> None:
    # Nets in paisa: Ali +35, Sara +15, Bilal -25, Dania -25. Each debtor's exact
    # split is 17.5 / 7.5, so per-debtor rounding alone would give Ali 36.
    debts = allocate_debts(
        {ALI: pkr("0.60"), SARA: pkr("0.40")},
        {person: pkr("0.25") for person in (ALI, SARA, BILAL, DANIA)},
    )
    assert triples(debts) == [
        (BILAL, ALI, "0.17"),
        (BILAL, SARA, "0.08"),
        (DANIA, ALI, "0.18"),
        (DANIA, SARA, "0.07"),
    ]


def test_result_does_not_depend_on_mapping_order() -> None:
    payments = {SARA: pkr("0.40"), ALI: pkr("0.60")}
    shares = {person: pkr("0.25") for person in (DANIA, BILAL, SARA, ALI)}
    reordered = allocate_debts(payments, shares)
    assert reordered == allocate_debts(
        dict(reversed(payments.items())), dict(reversed(shares.items()))
    )


def test_nobody_owes_when_everyone_paid_their_share() -> None:
    assert allocate_debts({ALI: pkr("5.00")}, {ALI: pkr("5.00")}) == []


def test_rejects_invalid_inputs() -> None:
    with pytest.raises(AllocationError, match="payer"):
        allocate_debts({}, {ALI: pkr("1")})
    with pytest.raises(AllocationError, match="share"):
        allocate_debts({ALI: pkr("1")}, {})
    with pytest.raises(AllocationError, match="more than zero"):
        allocate_debts({ALI: pkr("1"), SARA: pkr("0")}, {ALI: pkr("1")})
    with pytest.raises(AllocationError, match="same amount"):
        allocate_debts({ALI: pkr("1")}, {ALI: pkr("2")})
    with pytest.raises(CurrencyMismatchError):
        allocate_debts({ALI: pkr("1")}, {ALI: Money(100, "USD")})


def test_caps_the_number_of_people_on_an_expense() -> None:
    people = [uuid.UUID(int=i + 1) for i in range(MAX_EXPENSE_PEOPLE + 1)]
    payments = {people[0]: Money(len(people), "PKR")}
    with pytest.raises(AllocationError, match="at most"):
        allocate_debts(payments, {p: Money(1, "PKR") for p in people})
    allocate_debts(
        {people[0]: Money(MAX_EXPENSE_PEOPLE, "PKR")},
        {p: Money(1, "PKR") for p in people[:MAX_EXPENSE_PEOPLE]},
    )


@pytest.mark.parametrize("multiple", [0, 7, 10**10])
def test_worst_case_at_the_cap_is_fast(multiple: int) -> None:
    # Half creditors, half debtors, every net X with X = 50k + 25: each debtor's
    # exact split is k + 0.5 to every creditor, and per-row rounding gives every
    # tied extra unit to the first 25 creditors, so 625 units must be moved.
    half = MAX_EXPENSE_PEOPLE // 2
    amount = Money(half * multiple + half // 2, "PKR")
    creditors = [uuid.UUID(int=1000 + i) for i in range(half)]
    debtors = [uuid.UUID(int=1 + i) for i in range(half)]
    started = time.perf_counter()
    debts = allocate_debts(dict.fromkeys(creditors, amount), dict.fromkeys(debtors, amount))
    assert time.perf_counter() - started < 0.5
    received = dict.fromkeys(creditors, 0)
    paid = dict.fromkeys(debtors, 0)
    for debt in debts:
        assert debt.amount.minor_units in (multiple, multiple + 1)
        received[debt.creditor] += debt.amount.minor_units
        paid[debt.debtor] += debt.amount.minor_units
    assert set(received.values()) == set(paid.values()) == {amount.minor_units}


Ledger = tuple[dict[uuid.UUID, Money], dict[uuid.UUID, Money]]


@st.composite
def ledgers(draw: st.DrawFn, max_people: int = 8) -> Ledger:
    users = draw(st.lists(st.uuids(), min_size=1, max_size=max_people, unique=True))
    # Small totals force many rounding ties; large ones exercise big numbers.
    amount = draw(st.one_of(st.integers(1, 50), st.integers(1, 10**15)))
    payers = draw(
        st.lists(st.sampled_from(users), min_size=1, max_size=min(len(users), amount), unique=True)
    )
    sharers = draw(st.lists(st.sampled_from(users), min_size=1, max_size=len(users), unique=True))
    paid = partition(draw, amount, len(payers), 1)
    owed = partition(draw, amount, len(sharers), 0)
    return (
        {u: Money(p, "PKR") for u, p in zip(payers, paid, strict=True)},
        {u: Money(s, "PKR") for u, s in zip(sharers, owed, strict=True)},
    )


@settings(max_examples=400, deadline=None)
@given(ledgers())
def test_allocation_invariants(ledger: Ledger) -> None:
    check_invariants(ledger)


@settings(max_examples=60, deadline=None)
@given(ledgers(max_people=MAX_EXPENSE_PEOPLE))
def test_allocation_invariants_up_to_the_cap(ledger: Ledger) -> None:
    check_invariants(ledger)


def check_invariants(ledger: Ledger) -> None:
    payments, shares = ledger
    debts = allocate_debts(payments, shares)

    def units(m: dict[uuid.UUID, Money], u: uuid.UUID) -> int:
        return m[u].minor_units if u in m else 0

    people = payments.keys() | shares.keys()
    net = {u: units(payments, u) - units(shares, u) for u in people}
    positive_total = sum(n for n in net.values() if n > 0)

    pairs = {(d.debtor, d.creditor) for d in debts}
    assert len(pairs) == len(debts)
    balance = dict.fromkeys(people, 0)
    for debt in debts:
        assert debt.amount.minor_units > 0
        assert debt.amount.currency == "PKR"
        assert debt.debtor != debt.creditor
        assert (debt.creditor, debt.debtor) not in pairs
        assert net[debt.debtor] < 0
        assert net[debt.creditor] > 0
        # Within one minor unit of the exact net-first proportion.
        exact_numerator = -net[debt.debtor] * net[debt.creditor]
        assert abs(debt.amount.minor_units * positive_total - exact_numerator) < positive_total
        balance[debt.creditor] += debt.amount.minor_units
        balance[debt.debtor] -= debt.amount.minor_units
    assert balance == net
    assert sum(d.amount.minor_units for d in debts) == positive_total
    keys = [(d.debtor.int, d.creditor.int) for d in debts]
    assert keys == sorted(keys)
