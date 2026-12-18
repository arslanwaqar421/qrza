"""Fixed-window rate limits kept in Redis.

Each rule counts hits in the current window under its own key; once any rule is
over its limit the request gets 429 with Retry-After. If Redis cannot be reached
the request is refused with 503 (fail closed): a limit that silently stops
counting would leave sign-in open to guessing.

Keys hold a hash of the identifier (an email, an IP), never the value itself.
An IPv6 client is counted by its /64, the block one subscriber usually gets, so
it cannot dodge a per-address limit by walking through its own addresses.

``reserve`` and ``refund`` count only some outcomes: reserve a hit before the
attempt and refund it unless the attempt failed. Reserving first means parallel
attempts can never get past the limit together.
"""

import hashlib
import ipaddress
import math
import time
from collections.abc import Sequence
from dataclasses import dataclass

from redis.asyncio import Redis
from redis.exceptions import RedisError

from qrza.core.errors import ApiError
from qrza.core.logging import get_logger

KEY_PREFIX = "qrza:rl"
IPV6_CLIENT_PREFIX = 64
TOO_MANY_REQUESTS = 429

# Give one hit back, only if its window has not expired meanwhile (a DECR on a
# missing key would create one with no expiry).
_REFUND = (
    "if redis.call('exists', KEYS[1]) == 1 then return redis.call('decr', KEYS[1]) end return 0"
)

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


def client_key(host: str | None) -> str:
    """The identifier a client address is counted under: an IPv4 address as is
    (also when IPv4-mapped), an IPv6 address by its /64 network."""
    if not host:
        return "unknown"
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            return str(address.ipv4_mapped)
        return str(ipaddress.IPv6Network((address, IPV6_CLIENT_PREFIX), strict=False))
    return str(address)


@dataclass(frozen=True, slots=True)
class Reservation:
    """One hit counted by ``reserve``, to give back with ``refund``."""

    key: str


def _unavailable(rules: Sequence[RateRule]) -> ApiError:
    log.error("rate_limit_unavailable", scopes=[rule.scope for rule in rules])
    return ApiError(503, "service_unavailable", "Try again shortly.")


async def enforce(redis: "Redis", rules: Sequence[RateRule]) -> None:
    """Count one hit against every rule; raise 429 if any is over, 503 if Redis is down."""
    await _count(redis, rules)


async def within_limits(redis: "Redis", rules: Sequence[RateRule]) -> bool:
    """Count one hit against every rule, as ``enforce`` does, but answer False instead
    of raising 429 when any is over (503 still, if Redis is down). For limits whose
    refusal must not show: a 429 keyed on someone else's identifier would let anyone
    use up their budget and lock them out."""
    try:
        await _count(redis, rules)
    except ApiError as error:
        if error.status != TOO_MANY_REQUESTS:
            raise
        return False
    return True


async def reserve(redis: "Redis", rule: RateRule) -> Reservation:
    """Count one hit against rule, as ``enforce`` does; when it is over the limit the
    hit is given back before 429 is raised, so refused attempts count for nothing."""
    keys = await _count(redis, [rule], refund_if_limited=True)
    return Reservation(keys[0])


async def refund(redis: "Redis", reservation: Reservation) -> None:
    """Give back a reserved hit. Best effort: if Redis is gone, the hit stays counted."""
    try:
        await redis.eval(_REFUND, 1, reservation.key)
    except (RedisError, OSError, TimeoutError):
        log.warning("rate_limit_refund_failed")


async def _count(
    redis: "Redis", rules: Sequence[RateRule], *, refund_if_limited: bool = False
) -> list[str]:
    now = time.time()
    windows = [int(now // rule.window_seconds) for rule in rules]
    keys = [rule.key(window) for rule, window in zip(rules, windows, strict=True)]
    try:
        async with redis.pipeline(transaction=True) as pipe:
            for rule, key in zip(rules, keys, strict=True):
                pipe.incr(key)
                pipe.expire(key, rule.window_seconds + 1)
            results = await pipe.execute()
    except (RedisError, OSError, TimeoutError):
        raise _unavailable(rules) from None
    retry_after = 0
    for rule, window, count in zip(rules, windows, results[0::2], strict=True):
        if int(count) > rule.limit:
            window_end = (window + 1) * rule.window_seconds
            retry_after = max(retry_after, 1, math.ceil(window_end - now))
    if retry_after:
        if refund_if_limited:
            for key in keys:
                await refund(redis, Reservation(key))
        raise ApiError(
            TOO_MANY_REQUESTS,
            "rate_limited",
            "Too many requests. Try again later.",
            headers={"Retry-After": str(retry_after)},
        )
    return keys
