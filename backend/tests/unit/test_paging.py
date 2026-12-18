from fastapi import FastAPI
from fastapi.testclient import TestClient

from qrza.core.paging import OFFSET_MAX, PAGE_MAX, Limit, Offset, next_offset, split_page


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
