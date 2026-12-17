"""Fixed-window rate limits kept in Redis.

Each rule counts hits in the current window under its own key; once any rule is
over its limit the request gets 429 with Retry-After. If Redis cannot be reached
the request is refused with 503 (fail closed): a limit that silently stops
counting would leave sign-in open to guessing.

Keys hold a hash of the identifier (an email, an IP), never the value itself.
"""

import hashlib
import math
import time
from collections.abc import Sequence
from dataclasses import dataclass

from redis.asyncio import Redis
from redis.exceptions import RedisError

from qrza.core.errors import ApiError
from qrza.core.logging import get_logger

KEY_PREFIX = "qrza:rl"

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class RateRule:
    """At most ``limit`` hits per ``window_seconds`` for one (scope, identifier)."""

    scope: str
    identifier: str
    limit: int
    window_seconds: int = 60

    def key(self, window: int) -> str:
        digest = hashlib.sha256(self.identifier.encode()).hexdigest()[:32]
        return f"{KEY_PREFIX}:{self.scope}:{digest}:{window}"


async def enforce(redis: "Redis", rules: Sequence[RateRule]) -> None:
    """Count one hit against every rule; raise 429 if any is over, 503 if Redis is down."""
    now = time.time()
    windows = [int(now // rule.window_seconds) for rule in rules]
    try:
        async with redis.pipeline(transaction=True) as pipe:
            for rule, window in zip(rules, windows, strict=True):
                key = rule.key(window)
                pipe.incr(key)
                pipe.expire(key, rule.window_seconds + 1)
            results = await pipe.execute()
    except (RedisError, OSError, TimeoutError):
        log.error("rate_limit_unavailable", scopes=[rule.scope for rule in rules])
        raise ApiError(503, "service_unavailable", "Try again shortly.") from None
    retry_after = 0
    for rule, window, count in zip(rules, windows, results[0::2], strict=True):
        if int(count) > rule.limit:
            window_end = (window + 1) * rule.window_seconds
            retry_after = max(retry_after, 1, math.ceil(window_end - now))
    if retry_after:
        raise ApiError(
            429,
            "rate_limited",
            "Too many requests. Try again later.",
            headers={"Retry-After": str(retry_after)},
        )
