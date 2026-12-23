"""Ids for new rows: UUID v7 (RFC 9562), as API spec 1.2 asks, so ids sort by
creation time. Rows made before keep their v4 ids; both are plain uuids.

A v7 id carries the time it was made, to the millisecond; nothing secret
depends on ids being unguessable (tokens are separate, hashed secrets). Ids made
in the same millisecond are not ordered among themselves. The database makes
the same kind with ``app.uuid_v7()`` (migration 0049) for its column defaults.
"""

import os
import time
import uuid

_TIME_BITS = 48
_RANDOM_BITS = 128 - _TIME_BITS


def uuid7() -> uuid.UUID:
    millis = time.time_ns() // 1_000_000 & ((1 << _TIME_BITS) - 1)
    value = millis << _RANDOM_BITS | int.from_bytes(os.urandom(10)) & ((1 << _RANDOM_BITS) - 1)
    value = value & ~(0xF << 76) | 0x7 << 76  # version 7
    value = value & ~(0x3 << 62) | 0x2 << 62  # RFC 9562 variant
    return uuid.UUID(int=value)
