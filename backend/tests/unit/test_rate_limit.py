"""How client addresses are counted by the rate limits."""

import pytest

from qrza.core.rate_limit import RateRule, client_key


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
