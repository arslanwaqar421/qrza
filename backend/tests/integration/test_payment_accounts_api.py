"""Payment accounts and providers against the real database: validation, masking,
encryption at rest, who may see and reveal an account, and the audit of reveals."""

import base64
import uuid
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from qrza.core.config import LOCAL_PAYMENT_ACCOUNT_INDEX_KEY, LOCAL_PAYMENT_ACCOUNT_KEY
from qrza.core.db import TenantContext, sqlstate, tenant_session
from qrza.modules.payment_accounts.public import PaymentCipher

from ..unit.test_payment_accounts import make_iban
from .test_audit_api import log
from .test_groups_api import Api, Person, Team, api, codes, team
from .test_settlements_api import owing, pay, payment, policy

pytestmark = pytest.mark.integration

__all__ = ["api", "team"]  # fixtures used by name

ME = "/me/payment-accounts"
NO_STORE = "private, no-store"
LOCAL_DATA_KEY = base64.b64decode(LOCAL_PAYMENT_ACCOUNT_KEY)
LOCAL_INDEX_KEY = base64.b64decode(LOCAL_PAYMENT_ACCOUNT_INDEX_KEY)
MEEZAN_IBAN = make_iban("MEZN", "0000001234567890")
HBL_IBAN = make_iban("HABB", "0012345678901234")


async def providers(api: Api, who: Person) -> dict[str, dict[str, Any]]:
    found = await api.ok("GET", "/payment-providers", who)
    return {p["code"]: p for p in found["items"]}


async def add(api: Api, who: Person, code: str, **fields: Any) -> Any:
    provider = (await providers(api, who))[code]
    return await api.call(
        "POST", ME, who, {"provider_id": provider["id"], "account_title": who.name, **fields}
    )


async def added(api: Api, who: Person, code: str, **fields: Any) -> dict[str, Any]:
    response = await add(api, who, code, **fields)
    assert response.status_code == 201, response.text
    found: dict[str, Any] = response.json()
    return found


async def test_providers_list_banks_and_wallets(api: Api) -> None:
    who = await api.person("Ali")
    response = await api.call("GET", "/payment-providers", who)
    assert response.headers["cache-control"] == NO_STORE
    found = await providers(api, who)
    assert found["meezan"]["kind"] == "bank" and found["meezan"]["iban_supported"]
    assert found["jazzcash"]["kind"] == "wallet" and not found["jazzcash"]["iban_supported"]
    assert found["jazzcash"]["account_number_pattern"] == "^03[0-9]{9}$"
    assert "iban_bank_code" not in found["meezan"]


async def test_adding_validates_numbers_and_ibans(api: Api) -> None:
    who = await api.person("Ali")
    bad_checksum = MEEZAN_IBAN[:-1] + str((int(MEEZAN_IBAN[-1]) + 1) % 10)
    cases = [
        ("meezan", {"iban": bad_checksum}, "invalid_iban"),
        ("meezan", {"iban": HBL_IBAN}, "invalid_iban"),  # another bank's IBAN
        ("meezan", {"account_number": "12345678"}, "invalid_iban"),  # banks need the IBAN
        ("meezan", {"iban": MEEZAN_IBAN, "account_number": "12ab34"}, "invalid_account_number"),
        # A number typed beside the IBAN must be the account the IBAN names.
        ("meezan", {"iban": MEEZAN_IBAN, "account_number": "9876543210"}, "invalid_account_number"),
        ("jazzcash", {"account_number": "0300123"}, "invalid_account_number"),
        ("jazzcash", {}, "invalid_account_number"),
        ("jazzcash", {"account_number": "03001234567", "iban": MEEZAN_IBAN}, "invalid_iban"),
    ]
    for code, fields, error in cases:
        response = await add(api, who, code, **fields)
        assert codes(response) == [(422, error)], (code, fields)
        assert MEEZAN_IBAN not in response.text and HBL_IBAN not in response.text
    unknown = await api.call(
        "POST", ME, who, {"provider_id": str(uuid.uuid4()), "account_title": "Ali Khan"}
    )
    assert codes(unknown) == [(422, "invalid_provider")]
    short_title = await add(api, who, "jazzcash", account_number="03001234567", account_title="A")
    assert short_title.status_code == 422
    extra = await add(api, who, "jazzcash", account_number="03001234567", user_id=str(who.id))
    assert extra.status_code == 422


async def test_accounts_are_masked_encrypted_and_unique(api: Api, seed: AsyncEngine) -> None:
    who = await api.person("Ali")
    spaced = " ".join(MEEZAN_IBAN[i : i + 4] for i in range(0, 24, 4))
    response = await add(api, who, "meezan", iban=spaced, nickname="Salary")
    assert response.status_code == 201, response.text
    assert response.headers["cache-control"] == NO_STORE
    assert response.headers["etag"] == '"1"'
    bank = response.json()
    assert bank["masked_number"] == "•••• 7890"
    assert (bank["last4"], bank["has_iban"], bank["is_default"]) == ("7890", True, True)
    assert (bank["account_type"], bank["provider"]["code"]) == ("bank_account", "meezan")
    assert MEEZAN_IBAN not in response.text and "1234567890" not in response.text

    wallet = await added(api, who, "jazzcash", account_number="+92 300 1234567")
    assert (wallet["last4"], wallet["is_default"], wallet["has_iban"]) == ("4567", False, False)
    assert wallet["account_type"] == "mobile_wallet"

    # The same account again, however it is typed, is a duplicate.
    again = await add(api, who, "meezan", iban=MEEZAN_IBAN.lower())
    assert codes(again) == [(409, "duplicate_payment_account")]
    again = await add(api, who, "jazzcash", account_number="0300-1234567")
    assert codes(again) == [(409, "duplicate_payment_account")]
    # Someone else may add the same number.
    sara = await api.person("Sara")
    assert (await added(api, sara, "jazzcash", account_number="03001234567"))["last4"] == "4567"

    async with seed.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT account_number_ct, iban_ct, key_id, number_blind_index"
                    " FROM qrza.payment_accounts WHERE user_id = :u"
                ),
                {"u": who.id},
            )
        ).all()
    assert len(rows) == 2
    for row in rows:
        stored = bytes(row.account_number_ct) + bytes(row.iban_ct or b"")
        for plain in (MEEZAN_IBAN, "1234567890", "03001234567"):
            assert plain.encode() not in stored
        assert row.key_id == 1
        assert len(bytes(row.number_blind_index)) == 32


async def test_owners_rename_choose_a_default_and_deactivate(api: Api) -> None:
    who = await api.person("Ali")
    bank = await added(api, who, "meezan", iban=MEEZAN_IBAN, nickname="Salary")
    wallet = await added(api, who, "jazzcash", account_number="03001234567")
    path = f"{ME}/{bank['id']}"

    missing = await api.call("PATCH", path, who, {"nickname": "Main"})
    assert codes(missing) == [(428, "precondition_required")]
    headers = {**who.headers, "If-Match": '"7"'}
    stale = await api.http.patch(f"/api/v1{path}", json={"nickname": "Main"}, headers=headers)
    assert codes(stale) == [(412, "version_conflict")]
    headers = {**who.headers, "If-Match": '"1"'}
    renamed = await api.http.patch(
        f"/api/v1{path}", json={"account_title": "Ali Raza", "nickname": None}, headers=headers
    )
    assert renamed.status_code == 200, renamed.text
    assert (renamed.json()["account_title"], renamed.json()["nickname"]) == ("Ali Raza", None)
    assert renamed.headers["etag"] == '"2"'
    empty = await api.http.patch(f"/api/v1{path}", json={}, headers=headers)
    assert empty.status_code == 422
    number = await api.http.patch(
        f"/api/v1{path}", json={"account_number": "123456789"}, headers=headers
    )
    assert number.status_code == 422  # a different number is a new account

    chosen = await api.ok("POST", f"{ME}/{wallet['id']}/set-default", who)
    assert chosen["is_default"] is True
    mine = (await api.ok("GET", ME, who))["items"]
    assert [(a["id"], a["is_default"]) for a in mine] == [(wallet["id"], True), (bank["id"], False)]

    # Deactivating the default hands it to the newest other active account.
    gone = await api.ok("POST", f"{ME}/{wallet['id']}/deactivate", who)
    assert (gone["status"], gone["is_default"]) == ("deactivated", False)
    assert (await api.ok("POST", f"{ME}/{wallet['id']}/deactivate", who))["status"] == "deactivated"
    mine = (await api.ok("GET", ME, who))["items"]
    assert [(a["id"], a["is_default"], a["status"]) for a in mine] == [
        (bank["id"], True, "active"),
        (wallet["id"], False, "deactivated"),
    ]
    for action in ("set-default",):
        refused = await api.call("POST", f"{ME}/{wallet['id']}/{action}", who)
        assert codes(refused) == [(409, "payment_account_deactivated")]
    headers = {**who.headers, "If-Match": f'"{gone["version"]}"'}
    renamed_gone = await api.http.patch(
        f"/api/v1{ME}/{wallet['id']}", json={"nickname": "Old"}, headers=headers
    )
    assert codes(renamed_gone) == [(409, "payment_account_deactivated")]
    # The same number can be added again once the old account is deactivated.
    await added(api, who, "jazzcash", account_number="03001234567")

    # Nobody else reaches these accounts through /me.
    stranger = await api.person("Sara")
    for method, suffix in (("POST", "/set-default"), ("POST", "/deactivate"), ("POST", "/reveal")):
        refused = await api.call(method, f"{ME}/{bank['id']}{suffix}", stranger)
        assert codes(refused) == [(404, "payment_account_not_found")], suffix
    assert (await api.ok("GET", ME, stranger))["items"] == []


async def test_owners_reveal_only_soon_after_signing_in(api: Api, seed: AsyncEngine) -> None:
    who = await api.person("Ali")
    bank = await added(api, who, "meezan", iban=MEEZAN_IBAN)
    response = await api.call("POST", f"{ME}/{bank['id']}/reveal", who)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == NO_STORE
    assert response.json() == {
        "id": bank["id"],
        "account_number": "0000001234567890",
        "iban": MEEZAN_IBAN,
    }
    async with seed.begin() as conn:
        await conn.execute(
            text(
                "UPDATE qrza.auth_sessions SET created_at = now() - interval '6 minutes'"
                " WHERE user_id = :u"
            ),
            {"u": who.id},
        )
    stale = await api.call("POST", f"{ME}/{bank['id']}/reveal", who)
    assert codes(stale) == [(403, "reauthentication_required")]
    assert "0000001234567890" not in stale.text


async def test_a_typed_bank_number_without_the_ibans_zero_padding_is_kept(api: Api) -> None:
    who = await api.person("Ali")
    bank = await added(api, who, "meezan", iban=MEEZAN_IBAN, account_number="1234-567890")
    revealed = await api.ok("POST", f"{ME}/{bank['id']}/reveal", who)
    assert (revealed["account_number"], revealed["iban"]) == ("1234567890", MEEZAN_IBAN)


async def test_rotating_the_key_keeps_old_accounts_readable_and_unique(
    api: Api, seed: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    who = await api.person("Ali")
    old = await added(api, who, "jazzcash", account_number="03001234567")
    first: PaymentCipher = api.app.state.payment_cipher
    assert first.key_id == 1
    rotated = PaymentCipher({1: LOCAL_DATA_KEY, 2: bytes(range(64, 96))}, 2, LOCAL_INDEX_KEY)
    monkeypatch.setattr(api.app.state, "payment_cipher", rotated)

    # Sealed with key 1, still opens; new accounts are sealed with key 2.
    assert (await api.ok("POST", f"{ME}/{old['id']}/reveal", who))["account_number"] == (
        "03001234567"
    )
    new = await added(api, who, "meezan", iban=MEEZAN_IBAN)
    async with seed.connect() as conn:
        key_ids = dict(
            (
                await conn.execute(
                    text("SELECT id::text, key_id FROM qrza.payment_accounts WHERE user_id = :u"),
                    {"u": who.id},
                )
            ).all()
        )
    assert key_ids == {old["id"]: 1, new["id"]: 2}
    assert (await api.ok("POST", f"{ME}/{new['id']}/reveal", who))["iban"] == MEEZAN_IBAN
    # The duplicate check keeps its own key, so the same number is still caught.
    again = await add(api, who, "jazzcash", account_number="0300-1234567")
    assert codes(again) == [(409, "duplicate_payment_account")]


async def test_a_number_sealed_with_a_key_not_in_the_ring_is_never_shown(
    api: Api, seed: AsyncEngine
) -> None:
    who = await api.person("Ali")
    wallet = await added(api, who, "jazzcash", account_number="03001234567")
    async with seed.begin() as conn:
        await conn.execute(
            text("UPDATE qrza.payment_accounts SET key_id = 2 WHERE id = :id"),
            {"id": wallet["id"]},
        )
    refused = await api.call("POST", f"{ME}/{wallet['id']}/reveal", who)
    assert codes(refused) == [(503, "payment_account_unavailable")]
    assert "03001234567" not in refused.text


async def test_reveals_are_rate_limited(api: Api) -> None:
    who = await api.person("Ali")
    wallet = await added(api, who, "jazzcash", account_number="03001234567")
    for _ in range(10):
        await api.ok("POST", f"{ME}/{wallet['id']}/reveal", who)
    limited = await api.call("POST", f"{ME}/{wallet['id']}/reveal", who)
    assert codes(limited) == [(429, "reveal_rate_limited")]
    assert "03001234567" not in limited.text


async def test_own_and_others_reveals_share_one_hourly_limit(api: Api, team: Team) -> None:
    await owing(api, team)  # other owes member
    bank = await added(api, team.member, "meezan", iban=MEEZAN_IBAN)
    mine = await added(api, team.other, "jazzcash", account_number="03001234567")
    theirs = f"{team.path}/users/{team.member.id}/payment-accounts/{bank['id']}/reveal"
    for _ in range(5):
        await api.ok("POST", f"{ME}/{mine['id']}/reveal", team.other)
        await api.ok("POST", theirs, team.other)
    for path in (f"{ME}/{mine['id']}/reveal", theirs):
        limited = await api.call("POST", path, team.other)
        assert codes(limited) == [(429, "reveal_rate_limited")], path
        assert MEEZAN_IBAN not in limited.text and "03001234567" not in limited.text


async def test_only_someone_who_owes_sees_and_reveals_accounts(api: Api, team: Team) -> None:
    _, debt = await owing(api, team)  # other owes member
    bank = await added(api, team.member, "meezan", iban=MEEZAN_IBAN)
    old = await added(api, team.member, "jazzcash", account_number="03001234567")
    await api.ok("POST", f"{ME}/{old['id']}/deactivate", team.member)
    base = f"{team.path}/users/{team.member.id}/payment-accounts"

    seen = await api.call("GET", base, team.other)
    assert seen.status_code == 200, seen.text
    assert seen.headers["cache-control"] == NO_STORE
    assert [a["id"] for a in seen.json()["items"]] == [bank["id"]]  # active only, masked
    assert MEEZAN_IBAN not in seen.text

    # Nobody who owes the member nothing sees anything; the answer does not tell
    # whether the person exists.
    for who in (team.admin, team.owner):
        assert codes(await api.call("GET", base, who)) == [(404, "not_found")], who.name
    # A Viewer never sees someone else's accounts (API spec 3).
    assert codes(await api.call("GET", base, team.viewer)) == [(403, "forbidden")]
    nobody = f"{team.path}/users/{uuid.uuid4()}/payment-accounts"
    assert codes(await api.call("GET", nobody, team.other)) == [(404, "not_found")]
    assert codes(await api.call("GET", base, team.outsider)) == [(404, "not_found")]
    # The member does not owe the other.
    back = f"{team.path}/users/{team.other.id}/payment-accounts"
    assert codes(await api.call("GET", back, team.member)) == [(404, "not_found")]
    # Their own, through the workspace, too.
    assert len((await api.ok("GET", base, team.member))["items"]) == 1

    revealed = await api.call("POST", f"{base}/{bank['id']}/reveal", team.other)
    assert revealed.status_code == 200, revealed.text
    assert revealed.headers["cache-control"] == NO_STORE
    assert revealed.json()["iban"] == MEEZAN_IBAN
    for who, expected in ((team.admin, 404), (team.viewer, 403)):
        refused = await api.call("POST", f"{base}/{bank['id']}/reveal", who)
        assert refused.status_code == expected, who.name
        assert MEEZAN_IBAN not in refused.text
    deactivated = await api.call("POST", f"{base}/{old['id']}/reveal", team.other)
    assert codes(deactivated) == [(404, "payment_account_not_found")]
    wrong_owner = f"{team.path}/users/{team.other.id}/payment-accounts/{bank['id']}/reveal"
    assert codes(await api.call("POST", wrong_owner, team.member)) == [(404, "not_found")]

    # Each reveal is audited, naming who viewed whose account, never the number.
    page = await log(api, team, team.owner, action="payment_account.revealed")
    [event] = page["items"]
    assert event["summary"] == "Other viewed Member's payment account ending 7890"
    assert event["actor"]["id"] == str(team.other.id)
    assert (event["entity_type"], event["entity_id"]) == ("payment_account", bank["id"])
    assert event["after"] == {"owner_user_id": str(team.member.id), "last4": "7890"}
    assert MEEZAN_IBAN not in str(page) and "1234567890" not in str(page)

    # Once the debt is paid off, the accounts are out of sight again.
    paid = await pay(api, team, team.other, payment(debt, debt["outstanding"]))
    assert paid.status_code == 201, paid.text
    assert codes(await api.call("GET", base, team.other)) == [(404, "not_found")]
    again = await api.call("POST", f"{base}/{bank['id']}/reveal", team.other)
    assert codes(again) == [(404, "not_found")]


async def test_a_pending_payment_keeps_the_accounts_in_sight(api: Api, team: Team) -> None:
    await policy(api, team, "recipient_confirmation")
    _, debt = await owing(api, team)
    bank = await added(api, team.member, "meezan", iban=MEEZAN_IBAN)
    base = f"{team.path}/users/{team.member.id}/payment-accounts"
    paid = await pay(api, team, team.other, payment(debt, debt["outstanding"]))
    assert paid.status_code == 201, paid.text
    assert paid.json()["status"] == "pending"
    assert [a["id"] for a in (await api.ok("GET", base, team.other))["items"]] == [bank["id"]]


async def test_the_database_refuses_forged_rows(api: Api, team: Team) -> None:
    """qrza_app cannot change the sealed columns or reveal events it may not write."""
    bank = await added(api, team.member, "meezan", iban=MEEZAN_IBAN)
    sessions = api.app.state.session_factory
    own = TenantContext(user_id=team.member.id)
    for sql in (
        "UPDATE payment_accounts SET last4 = '0000' WHERE id = :id",
        "UPDATE payment_accounts SET user_id = :me WHERE id = :id",
        "DELETE FROM payment_accounts WHERE id = :id",
    ):
        with pytest.raises(DBAPIError) as refused:
            async with tenant_session(sessions, own) as s:
                await s.execute(text(sql), {"id": bank["id"], "me": team.other.id})
        assert sqlstate(refused.value) == "42501", sql
    with pytest.raises(DBAPIError) as reactivated:
        async with tenant_session(sessions, own) as s:
            await s.execute(
                text(
                    "UPDATE payment_accounts SET status = 'deactivated',"
                    " deactivated_at = now(), is_default = false WHERE id = :id"
                ),
                {"id": bank["id"]},
            )
            await s.execute(
                text(
                    "UPDATE payment_accounts SET status = 'active', deactivated_at = NULL"
                    " WHERE id = :id"
                ),
                {"id": bank["id"]},
            )
    assert sqlstate(reactivated.value) == "23514"
    # A reveal event for an account the caller cannot see (no debt to the member).
    context = TenantContext(user_id=team.admin.id, workspace_id=team.id)
    with pytest.raises(DBAPIError) as forged:
        async with tenant_session(sessions, context) as s:
            await s.execute(
                text(
                    "INSERT INTO audit_events (workspace_id, actor_user_id, actor_type, action,"
                    " entity_type, entity_id, summary) VALUES (:ws, :me, 'user',"
                    " 'payment_account.revealed', 'payment_account', :id, 'x')"
                ),
                {"ws": team.id, "me": team.admin.id, "id": bank["id"]},
            )
    assert sqlstate(forged.value) == "42501"
