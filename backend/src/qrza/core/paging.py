"""Offset paging for list endpoints.

A list takes ``limit`` (1 to ``PAGE_MAX``) and ``offset`` (0 to ``OFFSET_MAX``),
fetches ``limit + 1`` rows and answers ``next_offset``: the offset of the next
page, or None when there is none, or when it would be past ``OFFSET_MAX`` and so
refused if asked for.
"""

from collections.abc import Sequence
from typing import Annotated

from fastapi import Query

PAGE_MAX = 200
OFFSET_MAX = 10_000

Limit = Annotated[int, Query(ge=1, le=PAGE_MAX)]
Offset = Annotated[int, Query(ge=0, le=OFFSET_MAX)]


def next_offset(offset: int, limit: int, *, more: bool) -> int | None:
    """The next page's offset, if there are more rows and it can be asked for."""
    following = offset + limit
    return following if more and following <= OFFSET_MAX else None


def split_page[T](rows: Sequence[T], limit: int, offset: int) -> tuple[list[T], int | None]:
    """One page out of ``limit + 1`` fetched rows, and the next page's offset."""
    return list(rows[:limit]), next_offset(offset, limit, more=len(rows) > limit)
