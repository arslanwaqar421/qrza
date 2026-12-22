"""How client addresses are counted by the rate limits, and the RateLimit-* headers."""

import pytest
from starlette.types import Message, Receive, Scope, Send

from qrza.core import rate_limit
from qrza.core.rate_limit import RateLimitHeadersMiddleware, RateRule, RateState, client_key


@pytest.mark.parametrize(
    ("host", "key"),
    [
        ("203.0.113.7", "203.0.113.7"),
        ("::ffff:203.0.113.7", "203.0.113.7"),
        ("2001:db8:1:2:aaaa:bbbb:cccc:dddd", "2001:db8:1:2::/64"),
        ("2001:db8:1:2::1", "2001:db8:1:2::/64"),
        ("2001:db8:1:3::1", "2001:db8:1:3::/64"),
        (None, "unknown"),
        ("testclient", "testclient"),
    ],
)
def test_client_key(host: str | None, key: str) -> None:
    assert client_key(host) == key


def test_one_ipv6_subscriber_shares_one_counter() -> None:
    rules = [
        RateRule("login:ip", client_key(f"2001:db8:aa:bb:{suffix}"), 30)
        for suffix in ("1:2:3:4", "ffff:0:0:1", "dead:beef:0:9")
    ]
    assert len({rule.key(1) for rule in rules}) == 1
    other = RateRule("login:ip", client_key("2001:db8:aa:bc::1"), 30)
    assert other.key(1) != rules[0].key(1)


async def test_headers_show_the_limit_with_fewest_hits_left() -> None:
    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        holder = rate_limit._tightest.get()
        assert holder is not None
        holder.note(RateState(limit=600, remaining=599, reset=30))
        holder.note(RateState(limit=10, remaining=4, reset=50))
        holder.note(RateState(limit=5, remaining=4, reset=20))
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    sent: list[Message] = []

    async def send(message: Message) -> None:
        sent.append(message)

    async def receive() -> Message:
        return {"type": "http.request"}

    await RateLimitHeadersMiddleware(app)({"type": "http"}, receive, send)
    headers = dict(sent[0]["headers"])
    # Equal hits left: the one that resets later binds longer.
    assert headers[b"ratelimit-limit"] == b"10"
    assert headers[b"ratelimit-remaining"] == b"4"
    assert headers[b"ratelimit-reset"] == b"50"
    assert rate_limit.tightest() is None


async def test_no_limit_counted_means_no_headers() -> None:
    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})

    sent: list[Message] = []

    async def send(message: Message) -> None:
        sent.append(message)

    async def receive() -> Message:
        return {"type": "http.request"}

    await RateLimitHeadersMiddleware(app)({"type": "http"}, receive, send)
    assert sent[0]["headers"] == []
