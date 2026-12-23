"""New ids are UUID v7 (RFC 9562): version 7, the RFC variant, the time first."""

import time
import uuid

from qrza.core.ids import uuid7


def test_an_id_is_a_v7_carrying_the_time_it_was_made() -> None:
    before = time.time_ns() // 1_000_000
    made = uuid7()
    after = time.time_ns() // 1_000_000
    assert made.version == 7
    assert made.variant == uuid.RFC_4122
    assert before <= made.int >> 80 <= after


def test_ids_sort_by_time_and_differ() -> None:
    first = uuid7()
    time.sleep(0.002)
    second = uuid7()
    assert first < second
    assert len({uuid7() for _ in range(1000)}) == 1000
