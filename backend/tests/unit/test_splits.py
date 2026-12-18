import uuid
from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from qrza.core.money import MAX_EXPENSE_PEOPLE, CurrencyMismatchError, Money
from qrza.modules.expenses.domain.splits import (
    DuplicateParticipantError,
    ExactTotalError,
    InvalidWeightError,
    NoParticipantsError,
    Participant,
    PercentTotalError,
    Share,
    SplitInputMismatchError,
    SplitMethod,
    TooManyParticipantsError,
    ZeroAmountError,
    calculate_shares,
)
from tests.unit.strategies import partition

A, B, C = (uuid.UUID(int=i) for i in (1, 2, 3))


def pkr(value: str) -> Money:
    return Money.from_decimal(value, "PKR")


def amounts(shares: list[Share]) -> list[str]:
    return [str(s.amount.to_decimal()) for s in shares]


def test_equal_100_among_three_gives_the_extra_paisa_to_the_first() -> None:
    shares = calculate_shares(
        pkr("100.00"), SplitMethod.EQUAL, [Participant(A), Participant(B), Participant(C)]
    )
    assert [s.user_id for s in shares] == [A, B, C]
    assert amounts(shares) == ["33.34", "33.33", "33.33"]


def test_equal_ties_follow_input_order() -> None:
    shares = calculate_shares(
        pkr("0.02"), SplitMethod.EQUAL, [Participant(C), Participant(A), Participant(B)]
    )
    assert amounts(shares) == ["0.01", "0.01", "0.00"]


def test_exact_split_is_kept_as_given() -> None:
    people = [Participant(A, exact=pkr("10.00")), Participant(B, exact=pkr("0.00"))]
    shares = calculate_shares(pkr("10.00"), SplitMethod.EXACT, people)
    assert amounts(shares) == ["10.00", "0.00"]


def test_percentage_split_uses_largest_remainder() -> None:
    people = [
        Participant(A, percent=Decimal("33.3333")),
        Participant(B, percent=Decimal("33.3333")),
        Participant(C, percent=Decimal("33.3334")),
    ]
    shares = calculate_shares(pkr("100.00"), SplitMethod.PERCENTAGE, people)
    assert amounts(shares) == ["33.33", "33.33", "33.34"]


def test_shares_split_is_proportional() -> None:
    people = [Participant(A, shares=Decimal(2)), Participant(B, shares=Decimal("1.5"))]
    shares = calculate_shares(pkr("7.00"), SplitMethod.SHARES, people)
    assert amounts(shares) == ["4.00", "3.00"]


def test_rejects_zero_amount_and_empty_or_duplicate_participants() -> None:
    with pytest.raises(ZeroAmountError):
        calculate_shares(pkr("0"), SplitMethod.EQUAL, [Participant(A)])
    with pytest.raises(NoParticipantsError):
        calculate_shares(pkr("1"), SplitMethod.EQUAL, [])
    with pytest.raises(DuplicateParticipantError):
        calculate_shares(pkr("1"), SplitMethod.EQUAL, [Participant(A), Participant(A)])


def test_caps_the_number_of_participants() -> None:
    people = [Participant(uuid.UUID(int=i)) for i in range(MAX_EXPENSE_PEOPLE)]
    assert len(calculate_shares(pkr("1.00"), SplitMethod.EQUAL, people)) == MAX_EXPENSE_PEOPLE
    with pytest.raises(TooManyParticipantsError):
        calculate_shares(
            pkr("1.00"), SplitMethod.EQUAL, [*people, Participant(uuid.UUID(int=10**6))]
        )


@pytest.mark.parametrize(
    ("method", "participant"),
    [
        (SplitMethod.EQUAL, Participant(A, shares=Decimal(1))),
        (SplitMethod.EXACT, Participant(A)),
        (SplitMethod.PERCENTAGE, Participant(A, shares=Decimal(1))),
        (SplitMethod.SHARES, Participant(A, shares=Decimal(1), percent=Decimal(100))),
    ],
)
def test_rejects_inputs_that_do_not_match_the_method(
    method: SplitMethod, participant: Participant
) -> None:
    with pytest.raises(SplitInputMismatchError):
        calculate_shares(pkr("1"), method, [participant])


def test_rejects_exact_amounts_that_do_not_add_up() -> None:
    people = [Participant(A, exact=pkr("4.00")), Participant(B, exact=pkr("5.00"))]
    with pytest.raises(ExactTotalError):
        calculate_shares(pkr("10.00"), SplitMethod.EXACT, people)
    with pytest.raises(CurrencyMismatchError):
        calculate_shares(pkr("1.00"), SplitMethod.EXACT, [Participant(A, exact=Money(100, "USD"))])


def test_rejects_percentages_that_do_not_add_up_to_100() -> None:
    people = [Participant(A, percent=Decimal(50)), Participant(B, percent=Decimal("49.9999"))]
    with pytest.raises(PercentTotalError):
        calculate_shares(pkr("1"), SplitMethod.PERCENTAGE, people)


@pytest.mark.parametrize(
    ("method", "participant", "message"),
    [
        (SplitMethod.PERCENTAGE, Participant(A, percent=Decimal(0)), "above zero"),
        (SplitMethod.PERCENTAGE, Participant(A, percent=Decimal(-100)), "above zero"),
        (SplitMethod.PERCENTAGE, Participant(A, percent=Decimal("100.00001")), "too large"),
        (SplitMethod.PERCENTAGE, Participant(A, percent=Decimal("99.99999")), "decimal places"),
        (
            SplitMethod.PERCENTAGE,
            Participant(A, percent=Decimal("1" + "0" * 30 + "1E-30")),
            "decimal places",
        ),
        (SplitMethod.PERCENTAGE, Participant(A, percent=Decimal("NaN")), "finite"),
        (SplitMethod.SHARES, Participant(A, shares=Decimal(0)), "above zero"),
        (SplitMethod.SHARES, Participant(A, shares=Decimal("0.00001")), "decimal places"),
        (SplitMethod.SHARES, Participant(A, shares=Decimal(10) ** 8), "too large"),
        (SplitMethod.SHARES, Participant(A, shares=1), "finite"),  # type: ignore[arg-type]
        (SplitMethod.SHARES, Participant(A, shares=Decimal("1E-99999999")), "too many digits"),
        (SplitMethod.SHARES, Participant(A, shares=Decimal("1." + "0" * 5000)), "too many digits"),
        (SplitMethod.SHARES, Participant(A, shares=Decimal("0E+999999999")), "above zero"),
        (SplitMethod.SHARES, Participant(A, shares=Decimal("0E-999999999")), "above zero"),
        (
            SplitMethod.PERCENTAGE,
            Participant(A, percent=Decimal("1E-99999999")),
            "too many digits",
        ),
    ],
)
def test_rejects_weights_the_database_cannot_store(
    method: SplitMethod, participant: Participant, message: str
) -> None:
    with pytest.raises(InvalidWeightError, match=message):
        calculate_shares(pkr("1"), method, [participant])


def test_accepts_the_largest_storable_share_count() -> None:
    people = [Participant(A, shares=Decimal("99999999.9999")), Participant(B, shares=Decimal(1))]
    shares = calculate_shares(pkr("1.00"), SplitMethod.SHARES, people)
    assert amounts(shares) == ["1.00", "0.00"]


@st.composite
def weighted_splits(draw: st.DrawFn) -> tuple[Money, SplitMethod, list[Participant], list[int]]:
    amount = Money(draw(st.integers(1, 10**12)), draw(st.sampled_from(["PKR", "USD", "JPY"])))
    users = draw(st.lists(st.uuids(), min_size=1, max_size=MAX_EXPENSE_PEOPLE, unique=True))
    method = draw(st.sampled_from([SplitMethod.EQUAL, SplitMethod.PERCENTAGE, SplitMethod.SHARES]))
    if method is SplitMethod.EQUAL:
        weights = [1] * len(users)
        people = [Participant(u) for u in users]
    elif method is SplitMethod.PERCENTAGE:
        weights = partition(draw, 1_000_000, len(users), 1)
        people = [
            Participant(u, percent=Decimal(w).scaleb(-4))
            for u, w in zip(users, weights, strict=True)
        ]
    else:
        weights = draw(st.lists(st.integers(1, 10**8), min_size=len(users), max_size=len(users)))
        people = [
            Participant(u, shares=Decimal(w).scaleb(-4))
            for u, w in zip(users, weights, strict=True)
        ]
    return amount, method, people, weights


@settings(max_examples=300, deadline=None)
@given(weighted_splits())
def test_proportional_shares_add_up_and_stay_within_one_unit(
    case: tuple[Money, SplitMethod, list[Participant], list[int]],
) -> None:
    amount, method, people, weights = case
    shares = calculate_shares(amount, method, people)
    assert [s.user_id for s in shares] == [p.user_id for p in people]
    assert sum(s.amount.minor_units for s in shares) == amount.minor_units
    weight_sum = sum(weights)
    for share, weight in zip(shares, weights, strict=True):
        assert share.amount.currency == amount.currency
        # |share - amount * w / W| < 1 minor unit, in integers.
        assert abs(share.amount.minor_units * weight_sum - amount.minor_units * weight) < weight_sum


@st.composite
def exact_splits(draw: st.DrawFn) -> tuple[int, list[uuid.UUID], list[int]]:
    total = draw(st.integers(1, 10**9))
    users = draw(st.lists(st.uuids(), min_size=1, max_size=10, unique=True))
    return total, users, partition(draw, total, len(users), 0)


@settings(max_examples=100, deadline=None)
@given(exact_splits())
def test_exact_shares_are_returned_unchanged(
    case: tuple[int, list[uuid.UUID], list[int]],
) -> None:
    total, users, parts = case
    people = [Participant(u, exact=Money(p, "PKR")) for u, p in zip(users, parts, strict=True)]
    shares = calculate_shares(Money(total, "PKR"), SplitMethod.EXACT, people)
    assert [s.amount.minor_units for s in shares] == parts
