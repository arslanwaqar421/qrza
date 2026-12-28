"""Settlements through the API, against the real database."""

import asyncio
import uuid
from typing import Any

import httpx2
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from .test_expenses_api import body, post, trip
from .test_groups_api import Api, Person, Team, add, api, codes, create_group, team

pytestmark = pytest.mark.integration

__all__ = ["api", "team"]  # fixtures used by name


async def owing(api: Api, team: Team, amount: str = "300.00") -> tuple[str, dict[str, Any]]:
    """The member pays ``amount`` shared equally with ``other``; returns the group
    and the one debt (``other`` owes the member half)."""
    group = await trip(api, team)
    created = await post(
        api, team, group, team.member, body(team.member, team.member, team.other, amount=amount)
    )
    assert created.status_code == 201, created.text
    [debt] = created.json()["debts"]
    return group, debt


def payment(debt: dict[str, Any], amount: str, **extra: Any) -> dict[str, Any]:
    return {
        "debt_id": debt["id"],
        "amount": {"amount": amount, "currency": "PKR"},
        "method": "jazzcash",
        **extra,
    }


async def pay(
    api: Api, team: Team, who: Person, json: Any, key: str | None = None
) -> httpx2.Response:
    headers = {**who.headers, "Idempotency-Key": key or uuid.uuid4().hex}
    return await api.http.post(f"/api/v1{team.path}/settlements", json=json, headers=headers)


async def policy(api: Api, team: Team, value: str) -> None:
    await api.ok("PATCH", team.path, team.owner, {"settlement_policy": value})


async def outstanding(api: Api, team: Team, who: Person, expense_id: str) -> str:
    expense = await api.ok("GET", f"{team.path}/expenses/{expense_id}", who)
    return str(expense["debts"][0]["outstanding"]) if expense["debts"] else "0.00"


async def test_the_debtor_pays_and_the_debt_goes_down_at_once_under_automatic(
    api: Api, team: Team
) -> None:
    group, debt = await owing(api, team)
    paid = await pay(api, team, team.other, payment(debt, "100.00", note="half now"))
    assert paid.status_code == 201, paid.text
    settlement = paid.json()
    assert settlement["status"] == "completed"
    assert settlement["policy_applied"] == "automatic"
    assert settlement["payer"] == {"id": str(team.other.id), "display_name": "Other"}
    assert settlement["recipient"]["id"] == str(team.member.id)
    assert settlement["amount"] == {"amount": "100.00", "currency": "PKR"}
    assert settlement["group_id"] == group
    assert settlement["completed_at"] is not None
    assert paid.headers["cache-control"] == "private, no-store"
    assert await outstanding(api, team, team.member, settlement["expense_id"]) == "50.00"

    detail = await api.ok("GET", f"{team.path}/settlements/{settlement['id']}", team.member)
    assert [(h["from_status"], h["to_status"]) for h in detail["history"]] == [(None, "completed")]
    assert detail["history"][0]["note"] == "half now"


async def test_pending_payments_wait_for_the_recipient(api: Api, team: Team) -> None:
    await policy(api, team, "recipient_confirmation")
    _, debt = await owing(api, team)
    first = (await pay(api, team, team.other, payment(debt, "100.00"))).json()
    assert first["status"] == "pending"
    # A pending payment holds its amount: only 50.00 is left to record.
    over = await pay(api, team, team.other, payment(debt, "60.00"))
    assert codes(over) == [(422, "settlement_exceeds_outstanding")]
    assert await outstanding(api, team, team.member, first["expense_id"]) == "150.00"

    path = f"{team.path}/settlements/{first['id']}"
    assert codes(await api.call("POST", f"{path}/confirm", team.other)) == [
        (403, "not_settlement_recipient")
    ]
    assert codes(await api.call("POST", f"{path}/cancel", team.member)) == [
        (403, "not_settlement_payer")
    ]
    confirmed = await api.ok("POST", f"{path}/confirm", team.member)
    assert confirmed["status"] == "completed"
    assert confirmed["responded_at"] is not None
    assert await outstanding(api, team, team.member, first["expense_id"]) == "50.00"
    assert codes(await api.call("POST", f"{path}/reject", team.member)) == [
        (409, "settlement_not_pending")
    ]

    second = (await pay(api, team, team.other, payment(debt, "50.00"))).json()
    rejected = await api.ok(
        "POST", f"{team.path}/settlements/{second['id']}/reject", team.member, {"note": "Not seen"}
    )
    assert (rejected["status"], rejected["response_note"]) == ("rejected", "Not seen")
    third = (await pay(api, team, team.other, payment(debt, "50.00"))).json()
    cancelled = await api.ok("POST", f"{team.path}/settlements/{third['id']}/cancel", team.other)
    assert cancelled["status"] == "cancelled"
    history = await api.ok("GET", f"{team.path}/settlements/{third['id']}", team.other)
    assert [h["to_status"] for h in history["history"]] == ["pending", "cancelled"]


async def test_the_recipient_records_money_received_and_it_completes(api: Api, team: Team) -> None:
    await policy(api, team, "recipient_confirmation")
    _, debt = await owing(api, team)
    received = await pay(api, team, team.member, payment(debt, "150.00", method="cash"))
    assert received.status_code == 201, received.text
    assert received.json()["status"] == "completed"
    assert received.json()["recorded_by"] == str(team.member.id)
    assert await outstanding(api, team, team.member, received.json()["expense_id"]) == "0.00"
    again = await pay(api, team, team.other, payment(debt, "1.00"))
    assert codes(again) == [(409, "debt_not_open")]


async def test_the_same_key_replays_and_another_body_is_refused(api: Api, team: Team) -> None:
    _, debt = await owing(api, team)
    key = uuid.uuid4().hex
    first = await pay(api, team, team.other, payment(debt, "10.00"), key)
    replay = await pay(api, team, team.other, payment(debt, "10.00"), key)
    assert replay.status_code == 201
    assert replay.headers["idempotent-replayed"] == "true"
    assert replay.json()["id"] == first.json()["id"]
    different = await pay(api, team, team.other, payment(debt, "11.00"), key)
    assert codes(different) == [(409, "idempotency_key_reused")]
    # Racing requests with one key record one payment.
    raced_key = uuid.uuid4().hex
    raced = await asyncio.gather(
        *(pay(api, team, team.other, payment(debt, "5.00"), raced_key) for _ in range(3))
    )
    assert {r.status_code for r in raced} == {201}
    assert len({r.json()["id"] for r in raced}) == 1
    mine = await api.ok("GET", f"{team.path}/settlements", team.other, role="payer")
    assert len(mine["data"]) == 2
    # Paged by cursor, newest first; a cursor the list did not give out is a 400.
    path = f"{team.path}/settlements"
    first = await api.ok("GET", path, team.other, role="payer", limit=1)
    rest = await api.ok("GET", path, team.other, role="payer", limit=1, cursor=first["next_cursor"])
    assert [s["id"] for s in first["data"] + rest["data"]] == [s["id"] for s in mine["data"]]
    assert rest["next_cursor"] is None
    bad = await api.call("GET", path, team.other, cursor=first["next_cursor"] + "x")
    assert codes(bad) == [(400, "invalid_cursor")]

    missing = await api.http.post(
        f"/api/v1{team.path}/settlements", json=payment(debt, "1.00"), headers=team.other.headers
    )
    assert codes(missing) == [(428, "idempotency_key_required")]
    short = await pay(api, team, team.other, payment(debt, "1.00"), "short")
    assert codes(short) == [(422, "invalid_idempotency_key")]


async def test_only_the_two_people_on_a_debt_record_against_it(api: Api, team: Team) -> None:
    group, debt = await owing(api, team)
    # The owner is in the group and can see the debt, but is not on it.
    assert codes(await pay(api, team, team.owner, payment(debt, "1.00"))) == [(403, "forbidden")]
    # The admin is not in the group, so the debt is not even visible.
    assert codes(await pay(api, team, team.admin, payment(debt, "1.00"))) == [
        (404, "debt_not_found")
    ]
    await add(api, team, group, team.owner, team.viewer)
    assert codes(await pay(api, team, team.viewer, payment(debt, "1.00"))) == [(403, "forbidden")]
    assert (await pay(api, team, team.outsider, payment(debt, "1.00"))).status_code == 404
    unknown = payment(debt, "1.00")
    unknown["debt_id"] = str(uuid.uuid4())
    assert codes(await pay(api, team, team.other, unknown)) == [(404, "debt_not_found")]


async def test_bad_payments_are_refused(api: Api, team: Team) -> None:
    _, debt = await owing(api, team)
    too_much = await pay(api, team, team.other, payment(debt, "150.01"))
    assert codes(too_much) == [(422, "settlement_exceeds_outstanding")]
    usd = payment(debt, "1.00")
    usd["amount"]["currency"] = "USD"
    assert codes(await pay(api, team, team.other, usd)) == [(422, "invalid_settlement")]
    for bad in (
        payment(debt, "0.00"),
        payment(debt, "1.001"),
        {**payment(debt, "1.00"), "amount": {"amount": 1, "currency": "PKR"}},
        payment(debt, "1.00", method="bitcoin"),
        payment(debt, "1.00", note="x" * 501),
        payment(debt, "1.00", note="\u202eevil"),
        payment(debt, "1.00", status="completed"),
        payment(debt, "1.00", payer_user_id=str(team.member.id)),
    ):
        response = await pay(api, team, team.other, bad)
        assert response.status_code == 422, (bad, response.text)


async def test_settlements_are_seen_by_the_parties_and_the_group_only(api: Api, team: Team) -> None:
    _, debt = await owing(api, team)
    settlement = (await pay(api, team, team.other, payment(debt, "20.00"))).json()
    path = f"{team.path}/settlements/{settlement['id']}"
    assert (await api.ok("GET", path, team.owner))["id"] == settlement["id"]  # in the group
    assert codes(await api.call("GET", path, team.admin)) == [(404, "settlement_not_found")]
    assert (await api.ok("GET", path, team.admin, oversight="true"))["id"] == settlement["id"]
    assert codes(await api.call("GET", path, team.member, oversight="true")) == [(403, "forbidden")]
    assert (await api.ok("GET", f"{team.path}/settlements", team.admin))["data"] == []
    assert (await api.call("GET", path, team.outsider)).status_code == 404
    other_ws = (await api.ok("POST", "/workspaces", team.outsider, {"name": "Elsewhere"}))["id"]
    crossed = await api.call(
        "GET", f"/workspaces/{other_ws}/settlements/{settlement['id']}", team.outsider
    )
    assert codes(crossed) == [(404, "settlement_not_found")]
    received = await api.ok("GET", f"{team.path}/settlements", team.member, role="recipient")
    assert [s["id"] for s in received["data"]] == [settlement["id"]]
    assert (await api.ok("GET", f"{team.path}/settlements", team.member, role="payer"))[
        "data"
    ] == []
    listed = await api.call("GET", f"{team.path}/settlements", team.member)
    assert listed.headers["cache-control"] == "private, no-store"


async def test_a_paid_off_expense_can_no_longer_be_edited(api: Api, team: Team) -> None:
    _, debt = await owing(api, team)
    settlement = (await pay(api, team, team.other, payment(debt, "10.00"))).json()
    edit = await api.http.put(
        f"/api/v1{team.path}/expenses/{settlement['expense_id']}",
        json=body(team.member, team.member, team.other, reason="change"),
        headers={**team.member.headers, "If-Match": '"1"'},
    )
    assert codes(edit) == [(409, "settlements_exist")]


async def demote(api: Api, team: Team, who: Person) -> None:
    await api.ok("PATCH", f"{team.path}/members/{who.id}", team.owner, {"role": "viewer"})


async def test_a_retry_in_flight_replays_the_first_payment_in_full(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    """Retries that wait behind the first request replay it, even for the whole
    amount, which would otherwise fail the amount check once it is recorded."""
    _, debt = await owing(api, team)
    key = uuid.uuid4().hex
    async with seed.connect() as held:
        transaction = await held.begin()
        # Hold the debt's ledger lock, as the trigger takes it, so all three wait.
        await held.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
            {"k": f"qrza.debt:{debt['id']}"},
        )
        tasks = [
            asyncio.create_task(pay(api, team, team.other, payment(debt, "150.00"), key))
            for _ in range(3)
        ]
        async with seed.connect() as watcher:
            for _ in range(100):
                waiting = await watcher.scalar(
                    text(
                        "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted"
                    )
                )
                if waiting >= 3:
                    break
                await asyncio.sleep(0.05)
        assert waiting >= 3  # one on the debt, two on the key
        await transaction.rollback()
    raced = await asyncio.gather(*tasks)
    assert [r.status_code for r in raced] == [201] * 3, [r.text for r in raced]
    assert len({r.json()["id"] for r in raced}) == 1
    assert sorted(r.headers.get("idempotent-replayed", "") for r in raced) == ["", "true", "true"]
    mine = await api.ok("GET", f"{team.path}/settlements", team.other, debt_id=debt["id"])
    assert len(mine["data"]) == 1


async def test_a_key_is_per_workspace(api: Api, team: Team) -> None:
    _, debt = await owing(api, team)
    key = uuid.uuid4().hex
    first = await pay(api, team, team.other, payment(debt, "10.00"), key)
    assert first.status_code == 201, first.text
    ws2 = (await api.ok("POST", "/workspaces", team.member, {"name": "Second"}))["id"]
    await api.join(ws2, team.member, team.other, "member")
    second_team = Team(
        ws2, team.member, team.admin, team.member, team.other, team.viewer, team.outsider
    )
    group = await create_group(api, second_team, team.member)
    await add(api, second_team, group, team.member, team.other)
    created = await post(
        api, second_team, group, team.member, body(team.member, team.member, team.other)
    )
    assert created.status_code == 201, created.text
    [debt2] = created.json()["debts"]
    again = await pay(api, second_team, team.other, payment(debt2, "10.00"), key)
    assert again.status_code == 201, again.text
    assert "idempotent-replayed" not in again.headers
    assert again.json()["id"] != first.json()["id"]
    assert again.json()["debt_id"] == debt2["id"]


async def test_a_viewer_settles_their_own_debts(api: Api, team: Team) -> None:
    await policy(api, team, "recipient_confirmation")
    _, debt = await owing(api, team)
    await demote(api, team, team.other)
    await demote(api, team, team.member)
    path = f"{team.path}/settlements"
    # The debtor pays and withdraws it, the creditor rejects one and confirms another.
    for payer_action, recipient_action in (("cancel", None), (None, "reject"), (None, "confirm")):
        made = await pay(api, team, team.other, payment(debt, "150.00"))
        assert (made.status_code, made.json()["status"]) == (201, "pending"), made.text
        action, who = (
            (payer_action, team.other) if payer_action else (recipient_action, team.member)
        )
        await api.ok("POST", f"{path}/{made.json()['id']}/{action}", who)
    assert await outstanding(api, team, team.owner, made.json()["expense_id"]) == "0.00"
    # Settled, they can leave; before, they were stuck with the debt.
    await api.call("POST", f"{team.path}/leave", team.other)
    assert (await api.call("GET", team.path, team.other)).status_code == 404


async def bills(api: Api, team: Team, *amounts: str) -> tuple[str, list[dict[str, Any]]]:
    """One group where ``other`` owes the member half of each amount, oldest first."""
    group = await trip(api, team)
    debts = []
    for amount in amounts:
        draft = body(team.member, team.member, team.other, amount=amount)
        created = await post(api, team, group, team.member, draft)
        assert created.status_code == 201, created.text
        debts += created.json()["debts"]
    return group, debts


def together(items: list[tuple[dict[str, Any], str]], **extra: Any) -> dict[str, Any]:
    return {
        "items": [
            {"debt_id": debt["id"], "amount": {"amount": amount, "currency": "PKR"}}
            for debt, amount in items
        ],
        "method": "jazzcash",
        **extra,
    }


async def pay_together(
    api: Api, team: Team, who: Person, json: Any, key: str | None = None
) -> httpx2.Response:
    headers = {**who.headers, "Idempotency-Key": key or uuid.uuid4().hex}
    return await api.http.post(f"/api/v1{team.path}/settlements/batch", json=json, headers=headers)


async def test_one_payment_covers_several_debts(api: Api, team: Team) -> None:
    await policy(api, team, "recipient_confirmation")
    _, debts = await bills(api, team, "300.00", "100.00")
    key = uuid.uuid4().hex
    sent = together([(debts[0], "150.00"), (debts[1], "20.00")], note="both")
    paid = await pay_together(api, team, team.other, sent, key)
    assert paid.status_code == 201, paid.text
    assert paid.headers["cache-control"] == "private, no-store"
    made = paid.json()["data"]
    assert {(s["debt_id"], s["amount"]["amount"], s["status"], s["note"]) for s in made} == {
        (debts[0]["id"], "150.00", "pending", "both"),
        (debts[1]["id"], "20.00", "pending", "both"),
    }
    assert len({s["created_at"] for s in made}) == 1  # the apps show them as one payment

    # The same request again records nothing new; another body is refused.
    again = await pay_together(api, team, team.other, sent, key)
    assert again.headers["idempotent-replayed"] == "true"
    assert {s["id"] for s in again.json()["data"]} == {s["id"] for s in made}
    for other_body in (
        together([(debts[0], "150.00")], note="both"),
        together([(debts[0], "150.00"), (debts[1], "21.00")], note="both"),
        together([(debts[0], "150.00"), (debts[1], "20.00")]),
    ):
        reused = await pay_together(api, team, team.other, other_body, key)
        assert codes(reused) == [(409, "idempotency_key_reused")]

    ids = {"settlement_ids": [s["id"] for s in made]}
    path = f"{team.path}/settlements/batch"
    assert codes(await api.call("POST", f"{path}/confirm", team.other, ids)) == [
        (403, "not_settlement_recipient")
    ]
    assert codes(await api.call("POST", f"{path}/cancel", team.member, ids)) == [
        (403, "not_settlement_payer")
    ]
    noted = await api.call("POST", f"{path}/confirm", team.member, {**ids, "note": "x"})
    assert codes(noted) == [(422, "invalid_settlement")]
    confirmed = await api.ok("POST", f"{path}/confirm", team.member, ids)
    assert {s["status"] for s in confirmed["data"]} == {"completed"}
    left = [await outstanding(api, team, team.member, s["expense_id"]) for s in made]
    assert sorted(left) == ["0.00", "30.00"]
    assert codes(await api.call("POST", f"{path}/reject", team.member, ids)) == [
        (409, "settlement_not_pending")
    ]


async def test_a_batch_is_all_or_nothing(api: Api, team: Team) -> None:
    group, debts = await bills(api, team, "300.00", "100.00")
    [back] = (
        await post(
            api, team, group, team.other, body(team.other, team.member, team.other, amount="40.00")
        )
    ).json()["debts"]
    refused = [
        # One amount is over, so the other is not recorded either.
        ([(debts[0], "150.00"), (debts[1], "50.01")], (422, "settlement_exceeds_outstanding")),
        ([(debts[0], "1.00"), (debts[0], "1.00")], (422, "invalid_settlement")),
        # Owed the other way round.
        ([(debts[0], "1.00"), (back, "1.00")], (422, "invalid_settlement")),
        ([(debts[0], "1.00"), ({"id": str(uuid.uuid4())}, "1.00")], (404, "debt_not_found")),
        ([(debts[0], "1.00"), (debts[1], "0.00")], (422, "invalid_money")),
    ]
    for items, expected in refused:
        assert codes(await pay_together(api, team, team.other, together(items))) == [expected]
    assert codes(await pay_together(api, team, team.owner, together([(debts[0], "1.00")]))) == [
        (403, "forbidden")
    ]
    assert (await pay_together(api, team, team.other, together([]))).status_code == 422
    assert (await api.ok("GET", f"{team.path}/settlements", team.other))["data"] == []

    # One answered already: none of them moves.
    await policy(api, team, "recipient_confirmation")
    sent = together([(debts[0], "10.00"), (debts[1], "10.00")])
    made = (await pay_together(api, team, team.other, sent)).json()["data"]
    await api.ok("POST", f"{team.path}/settlements/{made[0]['id']}/confirm", team.member)
    ids = {"settlement_ids": [s["id"] for s in made]}
    answered = await api.call("POST", f"{team.path}/settlements/batch/reject", team.member, ids)
    assert codes(answered) == [(409, "settlement_not_pending")]
    left = await api.ok("GET", f"{team.path}/settlements/{made[1]['id']}", team.member)
    assert left["status"] == "pending"


async def test_the_recipient_records_several_and_others_race_without_a_deadlock(
    api: Api, team: Team
) -> None:
    await policy(api, team, "recipient_confirmation")
    _, debts = await bills(api, team, *["300.00"] * 6)
    forward = [(d, "5.00") for d in debts]
    received = await pay_together(api, team, team.member, together(forward, method="cash"))
    assert {s["status"] for s in received.json()["data"]} == {"completed"}
    waiting = (await pay_together(api, team, team.other, together(forward))).json()["data"]
    ids = [s["id"] for s in waiting]
    confirm = f"{team.path}/settlements/batch/confirm"
    raced = await asyncio.gather(
        pay_together(api, team, team.other, together(forward[::-1])),
        pay_together(api, team, team.member, together(forward)),
        api.call("POST", confirm, team.member, {"settlement_ids": ids[::-1]}),
        api.call("POST", confirm, team.member, {"settlement_ids": ids}),
        api.call("POST", f"{team.path}/settlements/{ids[3]}/confirm", team.member),
    )
    assert {r.status_code for r in raced[:2]} == {201}
    assert {r.status_code for r in raced[2:]} <= {200, 409}


async def test_answers_are_not_cached_and_only_the_recipient_confirms(api: Api, team: Team) -> None:
    await policy(api, team, "recipient_confirmation")
    _, debt = await owing(api, team)
    path = f"{team.path}/settlements"
    first = (await pay(api, team, team.other, payment(debt, "10.00"))).json()
    assert codes(await api.call("POST", f"{path}/{first['id']}/confirm", team.other)) == [
        (403, "not_settlement_recipient")
    ]
    confirmed = await api.call("POST", f"{path}/{first['id']}/confirm", team.member)
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.headers["cache-control"] == "private, no-store"
    second = (await pay(api, team, team.other, payment(debt, "10.00"))).json()
    rejected = await api.call("POST", f"{path}/{second['id']}/reject", team.member)
    assert rejected.headers["cache-control"] == "private, no-store"
    third = (await pay(api, team, team.other, payment(debt, "10.00"))).json()
    cancelled = await api.call("POST", f"{path}/{third['id']}/cancel", team.other)
    assert cancelled.headers["cache-control"] == "private, no-store"
