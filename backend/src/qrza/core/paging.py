"""Offset and cursor paging for list endpoints.

Offset paging (being replaced by cursor paging, below, list by list):

A list takes ``limit`` (1 to ``PAGE_MAX``) and ``offset`` (0 to ``OFFSET_MAX``),
fetches ``limit + 1`` rows and answers ``next_offset``: the offset of the next
page, or None when there is none, or when it would be past ``OFFSET_MAX`` and so
refused if asked for.
"""

import base64
import json
import re
import uuid
from collections.abc import Callable, Sequence
from datetime import date, datetime
from typing import Annotated

from fastapi import Query

from qrza.core.errors import ApiError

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


# ---------------------------------------------------------------- cursor paging
#
# API spec 1.3: ``?limit=25&cursor=...`` (1 to ``CURSOR_PAGE_MAX``) answered with
# ``next_cursor``. A cursor is base64url JSON of the last row's sort key, id
# last. It only says where a page starts: row-level security still filters every
# row, so a forged cursor shows nothing it should not. It is still read
# strictly, every value checked against the list's key shape, and anything else
# is a 400 invalid_cursor.

CURSOR_PAGE_DEFAULT = 25
CURSOR_PAGE_MAX = 100
CURSOR_MAX = 512
_CURSOR_TEXT_MAX = 256
_CURSOR = re.compile(r"[A-Za-z0-9_-]+")

type KeyValue = str | int | bool | date | datetime | uuid.UUID
type KeyShape = tuple[type[KeyValue], ...]

PageLimit = Annotated[int, Query(ge=1, le=CURSOR_PAGE_MAX)]
PageCursor = Annotated[str | None, Query()]


def _invalid_cursor() -> ApiError:
    return ApiError(400, "invalid_cursor", "the cursor is not one this list gave out")


def write_cursor(key: tuple[KeyValue, ...]) -> str:
    """The opaque cursor for a row's sort key."""
    values = [v.isoformat() if isinstance(v, date) else v for v in key]
    values = [str(v) if isinstance(v, uuid.UUID) else v for v in values]
    raw = json.dumps(values, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _read_value(kind: type[KeyValue], value: object) -> KeyValue:
    # bool before int: bool is an int in Python, and neither may stand for the other.
    if kind is bool or kind is int:
        if type(value) is not kind:
            raise ValueError
        return value
    if not isinstance(value, str) or len(value) > _CURSOR_TEXT_MAX:
        raise ValueError
    if kind is str:
        return value
    if kind is uuid.UUID:
        parsed_id = uuid.UUID(value)
        if str(parsed_id) != value:
            raise ValueError
        return parsed_id
    if kind is datetime:
        moment = datetime.fromisoformat(value)
        if moment.tzinfo is None:
            raise ValueError
        return moment
    if kind is date:
        return date.fromisoformat(value)
    raise ValueError  # pragma: no cover - a list's shape uses the types above


def read_cursor(value: str | None, shape: KeyShape) -> tuple[KeyValue, ...] | None:
    """The sort key a cursor names, or None for the first page; 400 invalid_cursor
    for anything this list could not have given out."""
    if value is None:
        return None
    if not 0 < len(value) <= CURSOR_MAX or not _CURSOR.fullmatch(value):
        raise _invalid_cursor()
    try:
        values = json.loads(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))
        if not isinstance(values, list) or len(values) != len(shape):
            raise ValueError
        return tuple(_read_value(kind, v) for kind, v in zip(shape, values, strict=True))
    except ValueError:  # also binascii.Error, UnicodeDecodeError, JSONDecodeError
        raise _invalid_cursor() from None


def after_key(columns: Sequence[str], *, descending: bool) -> str:
    """The keyset condition for rows after the cursor, when every column of the
    sort runs the same way; binds ``:after_0`` and on (``after_params``)."""
    marks = ", ".join(f":after_{i}" for i in range(len(columns)))
    return f"({', '.join(columns)}) {'<' if descending else '>'} ({marks})"


def after_key_first_descending(
    columns: Sequence[str], *, marks: Sequence[str] | None = None
) -> str:
    """The keyset condition for rows after the cursor when the sort's first
    column runs descending and the rest ascending (``ORDER BY a DESC, b, c``);
    binds ``:after_0`` and on. ``marks``, one per column, put an expression of a
    bound value in its place, such as ``lower(:after_1)`` for a sort on
    ``lower(name)`` whose cursor keeps the name as stored."""
    if marks is None:
        marks = [f":after_{i}" for i in range(len(columns))]
    lead, rest = columns[0], ", ".join(columns[1:])
    mark, later = marks[0], ", ".join(marks[1:])
    return f"({lead} < {mark} OR ({lead} = {mark} AND ({rest}) > ({later})))"


def after_params(key: tuple[KeyValue, ...]) -> dict[str, KeyValue]:
    return {f"after_{i}": v for i, v in enumerate(key)}


def cursor_page[T](
    rows: Sequence[T], limit: int, key: Callable[[T], tuple[KeyValue, ...]]
) -> tuple[list[T], str | None]:
    """One page out of ``limit + 1`` fetched rows, and the next page's cursor."""
    page = list(rows[:limit])
    return page, write_cursor(key(page[-1])) if len(rows) > limit else None
