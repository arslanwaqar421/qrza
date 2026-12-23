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
    OFFSET_MAX,
    PAGE_MAX,
    KeyShape,
    Limit,
    Offset,
    after_key,
    after_key_first_descending,
    after_params,
    cursor_page,
    next_offset,
    read_cursor,
    split_page,
    write_cursor,
)


def test_a_full_page_with_more_rows_points_to_the_next_one() -> None:
    page, following = split_page(list(range(4)), 3, 6)
    assert (page, following) == ([0, 1, 2], 9)


def test_the_last_page_has_no_next_offset() -> None:
    assert split_page(list(range(3)), 3, 6) == ([0, 1, 2], None)
    assert split_page([], 3, 0) == ([], None)


def test_the_next_offset_never_goes_past_the_largest_allowed() -> None:
    rows = list(range(PAGE_MAX + 1))
    assert split_page(rows, PAGE_MAX, OFFSET_MAX - PAGE_MAX)[1] == OFFSET_MAX
    assert split_page(rows, PAGE_MAX, OFFSET_MAX)[1] is None
    assert next_offset(OFFSET_MAX - 1, 2, more=True) is None
    assert next_offset(OFFSET_MAX - 2, 2, more=True) == OFFSET_MAX
    assert next_offset(0, 2, more=False) is None


def test_every_next_offset_given_is_accepted() -> None:
    app = FastAPI()

    @app.get("/items")
    async def items(limit: Limit = 50, offset: Offset = 0) -> dict[str, int]:
        return {"limit": limit, "offset": offset}

    client = TestClient(app)
    following = next_offset(OFFSET_MAX - PAGE_MAX, PAGE_MAX, more=True)
    assert client.get(f"/items?limit={PAGE_MAX}&offset={following}").status_code == 200
    for query in ("limit=0", f"limit={PAGE_MAX + 1}", "offset=-1", f"offset={OFFSET_MAX + 1}"):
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
