import base64
import json
import re
import uuid
from datetime import UTC, date, datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from qrza.core.errors import ApiError
from qrza.core.paging import (
    CURSOR_MAX,
    CURSOR_PAGE_DEFAULT,
    CURSOR_PAGE_MAX,
    KeyShape,
    PageLimit,
    after_key,
    after_key_first_descending,
    after_params,
    cursor_page,
    read_cursor,
    write_cursor,
)


def test_a_page_limit_is_1_to_100_and_25_by_default() -> None:
    app = FastAPI()

    @app.get("/items")
    async def items(limit: PageLimit = CURSOR_PAGE_DEFAULT) -> dict[str, int]:
        return {"limit": limit}

    client = TestClient(app)
    assert client.get("/items").json() == {"limit": 25}
    assert client.get(f"/items?limit={CURSOR_PAGE_MAX}").status_code == 200
    for query in ("limit=0", f"limit={CURSOR_PAGE_MAX + 1}", "limit=x"):
        assert client.get(f"/items?{query}").status_code == 422


# ---------------------------------------------------------------- cursors

KEY = (date(2026, 12, 18), datetime(2026, 12, 18, 9, 30, 0, 123456, tzinfo=UTC), uuid.uuid4())
SHAPE: KeyShape = (date, datetime, uuid.UUID)


def test_a_cursor_reads_back_as_the_key_it_was_written_from() -> None:
    cursor = write_cursor(KEY)
    assert re.fullmatch(r"[A-Za-z0-9_-]+", cursor)
    assert read_cursor(cursor, SHAPE) == KEY
    assert read_cursor(None, SHAPE) is None
    assert read_cursor(write_cursor(("Ali", 3, True)), (str, int, bool)) == ("Ali", 3, True)


def encoded(values: object) -> str:
    return base64.urlsafe_b64encode(json.dumps(values).encode()).rstrip(b"=").decode()


@pytest.mark.parametrize(
    "cursor",
    [
        "",
        "not base64!",
        "a" * (CURSOR_MAX + 1),
        "AAAA",  # not JSON
        encoded({"a": 1}),
        encoded([]),
        encoded(["2026-12-18", "2026-12-18T09:30:00+00:00"]),  # too short
        encoded(["2026-12-18", "2026-12-18T09:30:00+00:00", str(uuid.uuid4()), 1]),  # too long
        encoded(["2026-13-18", "2026-12-18T09:30:00+00:00", str(uuid.uuid4())]),
        encoded(["2026-12-18", "2026-12-18T09:30:00", str(uuid.uuid4())]),  # no time zone
        encoded(["2026-12-18", "2026-12-18T09:30:00+00:00", "not-a-uuid"]),
        encoded(["2026-12-18", "2026-12-18T09:30:00+00:00", uuid.uuid4().hex]),  # not canonical
        encoded([20261218, "2026-12-18T09:30:00+00:00", str(uuid.uuid4())]),
        encoded(["2026-12-18", None, str(uuid.uuid4())]),
    ],
)
def test_a_cursor_this_list_did_not_give_out_is_a_400(cursor: str) -> None:
    with pytest.raises(ApiError) as caught:
        read_cursor(cursor, SHAPE)
    assert (caught.value.status, caught.value.code) == (400, "invalid_cursor")


def test_ints_and_bools_do_not_stand_for_each_other() -> None:
    for values, shape in (([True], (int,)), ([1], (bool,)), (["x" * 300], (str,))):
        with pytest.raises(ApiError):
            read_cursor(encoded(values), shape)


def test_an_int_outside_bigint_is_a_400() -> None:
    for value in (2**63, -(2**63) - 1, 10**30):
        with pytest.raises(ApiError):
            read_cursor(encoded([value]), (int,))
    assert read_cursor(encoded([2**63 - 1]), (int,)) == (2**63 - 1,)


def test_a_cursor_page_points_past_its_last_row() -> None:
    rows = [(3, "c"), (2, "b"), (1, "a")]
    page, following = cursor_page(rows, 2, lambda r: r)
    assert page == rows[:2]
    assert following is not None
    assert read_cursor(following, (int, str)) == (2, "b")
    assert cursor_page(rows, 3, lambda r: r) == (rows, None)
    assert cursor_page([], 3, lambda r: r) == ([], None)


def test_the_keyset_condition_binds_every_column() -> None:
    assert after_key(["e.a", "e.id"], descending=True) == "(e.a, e.id) < (:after_0, :after_1)"
    assert after_key(["e.a"], descending=False) == "(e.a) > (:after_0)"
    assert after_params(("x", 1)) == {"after_0": "x", "after_1": 1}


def test_the_keyset_condition_for_a_descending_lead_then_ascending_columns() -> None:
    assert after_key_first_descending(["g.at", "g.id"]) == (
        "(g.at < :after_0 OR (g.at = :after_0 AND (g.id) > (:after_1)))"
    )
    shaped = after_key_first_descending(
        ["s", "lower(n)", "id"], marks=[":after_0", "lower(:after_1)", ":after_2"]
    )
    assert shaped == (
        "(s < :after_0 OR (s = :after_0 AND (lower(n), id) > (lower(:after_1), :after_2)))"
    )
