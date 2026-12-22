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

Every response to a request that counted against a limit carries
``RateLimit-Limit``, ``RateLimit-Remaining`` and ``RateLimit-Reset`` (seconds
until the window ends) for the tightest of them: the one with the fewest hits
left (API spec 1.4). ``RateLimitHeadersMiddleware`` adds them. Limits counted by
``within_limits``, or reserved with ``shown=False``, are left out: their state
must not show.
"""

import hashlib
import ipaddress
import math
import time
from collections.abc import Sequence
from contextvars import ContextVar
from dataclasses import dataclass

from redis.asyncio import Redis
from redis.exceptions import RedisError
from starlette.types import ASGIApp, Message, Receive, Scope, Send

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
class RateState:
    """Where one limit stands after a hit: its size, hits left and seconds to reset."""

    limit: int
    remaining: int
    reset: int


class _Tightest:
    """The tightest limit counted during one request; a mutable holder, so a hit
    counted in a task the request spawned is seen too."""

    __slots__ = ("state",)

    def __init__(self) -> None:
        self.state: RateState | None = None

    def note(self, state: RateState) -> None:
        current = self.state
        if current is None or (state.remaining, -state.reset) < (current.remaining, -current.reset):
            self.state = state


_tightest: ContextVar[_Tightest | None] = ContextVar("rate_limit_tightest", default=None)


def tightest() -> RateState | None:
    """The tightest limit counted so far in this request, if any."""
    holder = _tightest.get()
    return holder.state if holder is not None else None


class RateLimitHeadersMiddleware:
    """Adds the RateLimit-* headers of the request's tightest limit to its response."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        holder = _Tightest()
        token = _tightest.set(holder)

        async def send_with_headers(message: Message) -> None:
            state = holder.state
            if message["type"] == "http.response.start" and state is not None:
                headers = list(message.get("headers", []))
                headers.extend(
                    [
                        (b"ratelimit-limit", str(state.limit).encode()),
                        (b"ratelimit-remaining", str(state.remaining).encode()),
                        (b"ratelimit-reset", str(state.reset).encode()),
                    ]
                )
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_with_headers)
        finally:
            _tightest.reset(token)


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
        await _count(redis, rules, shown=False)
    except ApiError as error:
        if error.status != TOO_MANY_REQUESTS:
            raise
        return False
    return True


async def reserve(redis: "Redis", rule: RateRule, *, shown: bool = True) -> Reservation:
    """Count one hit against rule, as ``enforce`` does; when it is over the limit the
    hit is given back before 429 is raised, so refused attempts count for nothing.
    With ``shown=False`` its state stays out of the RateLimit-* headers, for a rule
    keyed on an identifier the caller may not own."""
    keys = await _count(redis, [rule], refund_if_limited=True, shown=shown)
    return Reservation(keys[0])


async def refund(redis: "Redis", reservation: Reservation) -> None:
    """Give back a reserved hit. Best effort: if Redis is gone, the hit stays counted."""
    try:
        await redis.eval(_REFUND, 1, reservation.key)
    except (RedisError, OSError, TimeoutError):
        log.warning("rate_limit_refund_failed")


async def _count(
    redis: "Redis",
    rules: Sequence[RateRule],
    *,
    refund_if_limited: bool = False,
    shown: bool = True,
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
    holder = _tightest.get() if shown else None
    for rule, window, count in zip(rules, windows, results[0::2], strict=True):
        reset = max(1, math.ceil((window + 1) * rule.window_seconds - now))
        if holder is not None:
            holder.note(RateState(rule.limit, max(0, rule.limit - int(count)), reset))
        if int(count) > rule.limit:
            retry_after = max(retry_after, reset)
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
