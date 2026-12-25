"""Moving payment account numbers to the current key after a rotation (migration 0066)."""

import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy import Row, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine
from structlog.testing import capture_logs

from qrza.modules.payment_accounts.public import (
    PaymentCipher,
    key_usage,
    reencrypt_accounts,
    report_reencryption,
)
from qrza.modules.payment_accounts.repo import reencryption as repo
from qrza.modules.payment_accounts.service import reencryption as service

from .helpers import Sessions, make_user, run
from .test_groups_api import Api, Person, api
from .test_payment_accounts_api import LOCAL_DATA_KEY, LOCAL_INDEX_KEY, ME, MEEZAN_IBAN, added

pytestmark = pytest.mark.integration

__all__ = ["api"]  # fixture used by name

NEW_KEY = bytes(range(100, 132))
LOST_KEY = bytes(range(150, 182))
LOST_ID = 90
BOTH = {1: LOCAL_DATA_KEY, 2: NEW_KEY}


def ring(keys: dict[int, bytes], current: int) -> PaymentCipher:
    return PaymentCipher(keys, current, LOCAL_INDEX_KEY)


@pytest.fixture(autouse=True)
async def back_to_key_1(app_sessions: Sessions, seed: AsyncEngine) -> AsyncIterator[None]:
    """The job covers the whole table: drop what other tests sealed with keys of their
    own, and put everything back under key 1 afterwards."""
    async with seed.begin() as conn:
        await conn.execute(text("DELETE FROM qrza.payment_accounts WHERE key_id <> 1"))
    yield
    async with seed.begin() as conn:
        await conn.execute(
            text("DELETE FROM qrza.payment_accounts WHERE key_id = :k"), {"k": LOST_ID}
        )
    await reencrypt_accounts(app_sessions, ring(BOTH, 1))


async def stored(seed: AsyncEngine, *users: uuid.UUID) -> dict[uuid.UUID, Row[Any]]:
    async with seed.connect() as conn:
        rows = await conn.execute(
            text("SELECT * FROM qrza.payment_accounts WHERE user_id = ANY(:u)"), {"u": list(users)}
        )
        return {r.id: r for r in rows}


async def reveal(api: Api, who: Person, account_id: str) -> Any:
    return await api.call("POST", f"{ME}/{account_id}/reveal", who)


def use(api: Api, cipher: PaymentCipher) -> None:
    """Restart the API on another ring."""
    api.app.state.payment_cipher = cipher


async def mixed(api: Api) -> tuple[Person, dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Ali's bank and a deactivated wallet under key 1, and a wallet added after the
    rotation, under key 2."""
    ali = await api.person("Ali")
    bank = await added(api, ali, "meezan", iban=MEEZAN_IBAN)
    gone = await added(api, ali, "easypaisa", account_number="03007654321")
    await api.ok("POST", f"{ME}/{gone['id']}/deactivate", ali)
    use(api, ring(BOTH, 2))
    wallet = await added(api, ali, "jazzcash", account_number="03001234567")
    return ali, bank, gone, wallet


async def test_a_mixed_table_moves_to_the_new_key_and_the_old_one_can_go(
    api: Api, app_sessions: Sessions, seed: AsyncEngine
) -> None:
    ali, bank, gone, wallet = await mixed(api)
    before = await stored(seed, ali.id)
    assert (await key_usage(app_sessions))[1] >= 2

    done = await reencrypt_accounts(app_sessions, ring(BOTH, 2))

    assert done.resealed >= 2 and done.unreadable == {} and done.left == {}
    assert set(await key_usage(app_sessions)) == {2}
    after = await stored(seed, ali.id)
    for account_id, row in after.items():
        old = before[account_id]
        assert row.key_id == 2
        # Nothing the owner can see changed, nor the duplicate check.
        for column in ("version", "updated_at", "last4", "number_blind_index", "status"):
            assert getattr(row, column) == getattr(old, column), column
    untouched = uuid.UUID(wallet["id"])
    assert after[untouched].account_number_ct == before[untouched].account_number_ct

    use(api, ring({2: NEW_KEY}, 2))  # the old key is gone from the ring
    shown = (await reveal(api, ali, bank["id"])).json()
    assert (shown["iban"], shown["account_number"][-10:]) == (MEEZAN_IBAN, "1234567890")
    assert (await reveal(api, ali, gone["id"])).json()["account_number"] == "03007654321"
    assert (await reveal(api, ali, wallet["id"])).json()["account_number"] == "03001234567"


async def test_an_interrupted_run_keeps_its_progress_and_can_be_run_again(
    api: Api, app_sessions: Sessions, seed: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    ali = await api.person("Ali")
    for n in range(4):
        await added(api, ali, "jazzcash", account_number=f"0300123456{n}")
    assert (await reencrypt_accounts(app_sessions, ring(BOTH, 2))).left == {}
    await reencrypt_accounts(app_sessions, ring(BOTH, 1))
    total = (await key_usage(app_sessions))[1]
    calls = 0
    reseal = repo.reseal

    async def dies_midway(*args: Any, **kwargs: Any) -> bool:
        nonlocal calls
        calls += 1
        if calls == 4:  # batches of 2: the second one is half done
            raise ConnectionResetError
        return await reseal(*args, **kwargs)

    monkeypatch.setattr(service.repo, "reseal", dies_midway)
    with pytest.raises(ConnectionResetError):
        await reencrypt_accounts(app_sessions, ring(BOTH, 2), batch=2)
    monkeypatch.undo()
    # The first batch is kept, the half-done one rolled back.
    assert await key_usage(app_sessions) == {1: total - 2, 2: 2}

    done = await reencrypt_accounts(app_sessions, ring(BOTH, 2), batch=2)
    assert (done.resealed, done.left) == (total - 2, {})
    again = await reencrypt_accounts(app_sessions, ring(BOTH, 2))
    assert (again.resealed, again.left) == (0, {})
    use(api, ring({2: NEW_KEY}, 2))
    for account_id in await stored(seed, ali.id):
        assert (await reveal(api, ali, str(account_id))).status_code == 200


async def test_a_missing_key_is_reported_loudly_and_its_rows_are_left_alone(
    api: Api, app_sessions: Sessions, seed: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    ali = await api.person("Ali")
    use(api, ring({LOST_ID: LOST_KEY}, LOST_ID))
    lost = await added(api, ali, "jazzcash", account_number="03001234567")
    use(api, ring({1: LOCAL_DATA_KEY}, 1))
    good = await added(api, ali, "easypaisa", account_number="03007654321")
    before = await stored(seed, ali.id)

    done = await reencrypt_accounts(app_sessions, ring(BOTH, 2))

    assert done.unreadable == {LOST_ID: 1} and done.left == {LOST_ID: 1}
    after = await stored(seed, ali.id)
    assert after[uuid.UUID(lost["id"])] == before[uuid.UUID(lost["id"])]
    assert after[uuid.UUID(good["id"])].key_id == 2  # the rest still moved
    alerts: list[str] = []
    monkeypatch.setattr(service, "alert", lambda message, **_: alerts.append(message))
    with capture_logs() as logs:
        report_reencryption(done)
    assert [e["log_level"] for e in logs] == ["error"]
    assert str(LOST_ID) in alerts[0]


async def test_a_row_changed_since_it_was_read_is_not_overwritten(
    api: Api, app_sessions: Sessions, seed: AsyncEngine
) -> None:
    ali = await api.person("Ali")
    account = uuid.UUID((await added(api, ali, "jazzcash", account_number="03001234567"))["id"])
    sql = "SELECT app.reseal_payment_account(:a, :old, :new, :number, :iban) AS done"
    blob = b"x" * 40

    async def reseal(user: uuid.UUID | None = None, **over: Any) -> bool:
        params = {"a": account, "old": 1, "new": 2, "number": blob, "iban": None, **over}
        [row] = await run(app_sessions, sql, user=user, **params)
        return bool(row.done)

    before = await stored(seed, ali.id)
    assert not await reseal(old=3)  # another run moved it first
    assert not await reseal(new=1)  # to the same key
    assert not await reseal(iban=blob)  # a wallet has no IBAN to replace
    assert not await reseal(user=ali.id)  # only the system, never a signed-in user
    assert await stored(seed, ali.id) == before


async def test_only_the_system_reads_across_owners(api: Api, app_sessions: Sessions) -> None:
    ali = await api.person("Ali")
    await added(api, ali, "jazzcash", account_number="03001234567")
    other = await make_user(app_sessions)
    for sql in (
        "SELECT * FROM app.payment_account_key_usage()",
        "SELECT * FROM app.payment_accounts_to_reseal(2, NULL, 10)",
    ):
        assert await run(app_sessions, sql) != []
        for user in (ali.id, other):
            assert await run(app_sessions, sql, user=user) == []
    # The table itself stays closed to the app, with nobody in context too.
    assert await run(app_sessions, "SELECT id FROM payment_accounts") == []
    with pytest.raises(DBAPIError):
        await run(app_sessions, "UPDATE payment_accounts SET key_id = 2", user=ali.id)
