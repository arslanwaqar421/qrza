"""The database makes v7 ids too (migration 0049), for the columns it fills."""

import time
import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from .helpers import Sessions, run


async def test_the_database_makes_v7_ids_as_the_app_role(app_sessions: Sessions) -> None:
    before = time.time_ns() // 1_000_000
    [row] = await run(app_sessions, "SELECT app.uuid_v7() AS id")
    after = time.time_ns() // 1_000_000
    made: uuid.UUID = row.id
    assert made.version == 7
    assert made.variant == uuid.RFC_4122
    # The database clock may lead or lag a little behind this one.
    assert before - 1000 <= made.int >> 80 <= after + 1000


async def test_no_table_still_defaults_to_v4_ids(seed: AsyncEngine) -> None:
    async with seed.connect() as conn:
        result = await conn.execute(
            text(
                "SELECT table_name, column_default FROM information_schema.columns"
                " WHERE table_schema = 'qrza' AND column_name = 'id'"
                " AND column_default LIKE '%uuid%'"
            )
        )
        defaults = {r.table_name: r.column_default for r in result}
    assert len(defaults) == 11
    assert set(defaults.values()) == {"app.uuid_v7()"}
