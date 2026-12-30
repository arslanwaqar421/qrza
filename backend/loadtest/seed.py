"""Seed the load-test database (docs/load-test.md).

100 workspaces of 50 members (5,000 users), each with one 50-person group, four
groups of 10 and about 200 expenses. Users, workspaces and groups are inserted
as the superuser; every expense goes through the app's own posting code as
qrza_app, under row-level security. Writes the manifest k6 reads.

Refuses any database that is not a local or test one named ``*_loadtest``.
"""

import argparse
import asyncio
import json
import os
import random
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import make_url

from qrza.core.config import Environment, Settings
from qrza.core.db import TenantContext, create_engine, create_session_factory, tenant_session
from qrza.core.ids import uuid7
from qrza.core.money import Money
from qrza.core.reconciliation import find_mismatches
from qrza.modules.auth.public import PasswordWork
from qrza.modules.expenses.public import ExpenseDraft, Participant, SplitMethod, post_expense

ALLOWED_ENVIRONMENTS = ("local", "test")
DATABASE_SUFFIX = "_loadtest"

# A test password for a throwaway database, not a secret.
PASSWORD = "loadtest-password-1"  # noqa: S105
CURRENCY = "PKR"
# The "Food & Dining" system category (migration 0004).
CATEGORY = uuid.uuid5(uuid.UUID("6f1d3c52-6b0e-4a43-9a51-6a2b8f0c4e11"), "Food & Dining")

WORKSPACES = 100
MEMBERS = 50
SMALL_GROUPS = 4
SMALL_GROUP_SIZE = 10
EXPENSES = 200
POSTING_CONCURRENCY = 10
# Debts per workspace large enough that small payments never use them up.
SETTLEMENT_PAIRS = 7
SETTLEMENT_DEBT = "1000000.00"


class UnsafeTargetError(RuntimeError):
    """The seed was pointed at a database it must not write to."""


def check_target(environment: str | None, *database_urls: str | None) -> None:
    """Raise unless this is a local or test run and every database ends in _loadtest."""
    if environment not in ALLOWED_ENVIRONMENTS:
        raise UnsafeTargetError(
            f"QRZA_ENVIRONMENT must be one of {', '.join(ALLOWED_ENVIRONMENTS)},"
            f" not {environment!r}"
        )
    for url in database_urls:
        name = make_url(url).database if url else None
        if not name or not name.endswith(DATABASE_SUFFIX):
            raise UnsafeTargetError(f"the database name must end in {DATABASE_SUFFIX}: {name!r}")


def _insert(table: str, columns: str) -> Any:
    names = ", ".join(f":{c.strip()}" for c in columns.split(","))
    return text(f"INSERT INTO qrza.{table} ({columns}) VALUES ({names})")  # noqa: S608 - constants


async def _seed_people(admin: Any, password_hash: str, count: int) -> list[dict[str, Any]]:
    """Users, workspaces, memberships and groups; returns the manifest's workspaces."""
    workspaces: list[dict[str, Any]] = []
    now = datetime.now(UTC)
    for w in range(count):
        ws = uuid7()
        members = [
            {"id": uuid7(), "email": f"w{w:03d}m{m:02d}@loadtest.example.com"}
            for m in range(MEMBERS)
        ]
        owner = members[0]["id"]
        # Odd workspaces wait for the recipient, so there are payments to confirm.
        policy = "recipient_confirmation" if w % 2 else "automatic"
        ids = [m["id"] for m in members]
        groups = [{"id": uuid7(), "members": ids}]
        groups += [
            {"id": uuid7(), "members": ids[g * SMALL_GROUP_SIZE : (g + 1) * SMALL_GROUP_SIZE]}
            for g in range(SMALL_GROUPS)
        ]
        async with admin.begin() as session:
            # The guard triggers ask which workspace is being written.
            await session.execute(
                text(
                    "SELECT set_config('app.user_id', :u, true),"
                    " set_config('app.workspace_id', :w, true)"
                ),
                {"u": str(owner), "w": str(ws)},
            )
            await session.execute(
                _insert("users", "id, email, password_hash, display_name, email_verified_at"),
                [
                    {
                        "id": m["id"],
                        "email": m["email"],
                        "password_hash": password_hash,
                        "display_name": f"Load {w:03d}-{i:02d}",
                        "email_verified_at": now,
                    }
                    for i, m in enumerate(members)
                ],
            )
            await session.execute(
                _insert(
                    "workspaces",
                    "id, type, name, base_currency, settlement_policy, owner_user_id, created_by",
                ),
                {
                    "id": ws,
                    "type": "organization",
                    "name": f"Load test {w:03d}",
                    "base_currency": CURRENCY,
                    "settlement_policy": policy,
                    "owner_user_id": owner,
                    "created_by": owner,
                },
            )
            await session.execute(
                _insert("workspace_members", "workspace_id, user_id, role, joined_via"),
                [
                    {
                        "workspace_id": ws,
                        "user_id": user,
                        "role": "owner" if user == owner else "member",
                        "joined_via": "created" if user == owner else "direct",
                    }
                    for user in ids
                ],
            )
            for n, group in enumerate(groups):
                await session.execute(
                    _insert("groups", "id, workspace_id, name, created_by"),
                    {
                        "id": group["id"],
                        "workspace_id": ws,
                        "name": f"Group {n}",
                        "created_by": owner,
                    },
                )
                await session.execute(
                    _insert(
                        "group_participants",
                        "workspace_id, group_id, user_id, participant_type, added_by, joined_via",
                    ),
                    [
                        {
                            "workspace_id": ws,
                            "group_id": group["id"],
                            "user_id": user,
                            "participant_type": "member",
                            "added_by": owner,
                            "joined_via": "creator" if user == owner else "direct",
                        }
                        for user in group["members"]
                    ],
                )
        workspaces.append({"id": ws, "policy": policy, "members": members, "groups": groups})
    return workspaces


def _expense(rng: random.Random, group: dict[str, Any], n: int) -> tuple[uuid.UUID, ExpenseDraft]:
    """One seeded expense and its payer: mostly small equal or shares splits."""
    ids: list[uuid.UUID] = group["members"]
    size = len(ids) if n % 20 == 0 else rng.randint(2, 8)
    people = rng.sample(ids, size)
    payer = people[0]
    amount = Money.from_decimal(f"{rng.randint(200, 20000)}.00", CURRENCY)
    method = SplitMethod.SHARES if n % 4 == 0 else SplitMethod.EQUAL
    participants = [
        Participant(user_id=p, shares=Decimal(1) if method is SplitMethod.SHARES else None)
        for p in people
    ]
    return payer, ExpenseDraft(
        title=f"Seeded expense {n}",
        amount=amount,
        category_id=CATEGORY,
        expense_date=(datetime.now(UTC) - timedelta(days=rng.randint(0, 180))).date(),
        split_method=method,
        payers={payer: amount},
        participants=participants,
    )


async def _post(
    sessions: Any, ws: uuid.UUID, group: uuid.UUID, payer: uuid.UUID, draft: ExpenseDraft
) -> uuid.UUID:
    async with tenant_session(sessions, TenantContext(user_id=payer, workspace_id=ws)) as session:
        return await post_expense(session, ws, group, draft)


def _settlement_expense(debtor: uuid.UUID, creditor: uuid.UUID) -> ExpenseDraft:
    """A large debt that k6 pays off bit by bit."""
    amount = Money.from_decimal(SETTLEMENT_DEBT, CURRENCY)
    return ExpenseDraft(
        title="Settlement target",
        amount=amount,
        category_id=CATEGORY,
        expense_date=datetime.now(UTC).date(),
        split_method=SplitMethod.EXACT,
        payers={creditor: amount},
        participants=[Participant(user_id=debtor, exact=amount)],
    )


async def _seed_expenses(sessions: Any, admin: Any, workspaces: list[dict[str, Any]]) -> None:
    # Workspaces in parallel, each one's expenses in turn: the ledger locks a
    # group while it posts, so posting into one workspace at once only queues.
    limit = asyncio.Semaphore(POSTING_CONCURRENCY)
    done = 0

    async def fill(index: int, workspace: dict[str, Any]) -> None:
        nonlocal done
        async with limit:
            await _fill_workspace(sessions, admin, workspace, random.Random(index))  # noqa: S311
        done += 1
        if done % 10 == 0:
            print(f"expenses posted for {done} of {len(workspaces)} workspaces", flush=True)

    await asyncio.gather(*(fill(i, w) for i, w in enumerate(workspaces)))


async def _fill_workspace(
    sessions: Any, admin: Any, workspace: dict[str, Any], rng: random.Random
) -> None:
    for n in range(EXPENSES - SETTLEMENT_PAIRS):
        # Half in the 50-person group, the rest spread over the small ones.
        group = workspace["groups"][0 if n % 2 == 0 else 1 + (n // 2) % SMALL_GROUPS]
        payer, draft = _expense(rng, group, n)
        await _post(sessions, workspace["id"], group["id"], payer, draft)

    big = workspace["groups"][0]["id"]
    workspace["settlements"] = []
    # The last members of the workspace, in pairs, one pair per settling user.
    ids = [m["id"] for m in workspace["members"][-2 * SETTLEMENT_PAIRS :]]
    for debtor, creditor in zip(ids[::2], ids[1::2], strict=True):
        draft = _settlement_expense(debtor, creditor)
        expense = await _post(sessions, workspace["id"], big, creditor, draft)
        async with admin.begin() as session:
            debt = await session.scalar(
                text("SELECT id FROM qrza.debts WHERE expense_id = :e"), {"e": expense}
            )
        workspace["settlements"].append({"debt_id": debt, "debtor": debtor, "creditor": creditor})


async def seed(settings: Settings, manifest: Path, count: int) -> None:
    admin_engine = create_engine(
        settings.model_copy(update={"database_url": settings.database_admin_url})
    )
    app_engine = create_engine(settings)
    admin = create_session_factory(admin_engine)
    sessions = create_session_factory(app_engine)
    try:
        password_hash = await PasswordWork(1, 60).hash(PASSWORD)
        workspaces = await _seed_people(admin, password_hash, count)
        await _seed_expenses(sessions, admin, workspaces)
        mismatches = await find_mismatches(sessions)
        if mismatches:
            raise RuntimeError(f"the seeded ledger does not reconcile: {mismatches}")
        async with admin.begin() as session:
            # The seed's notification events are history, not load: without this the
            # worker would still be delivering them while k6 measures.
            await session.execute(text("SET LOCAL session_replication_role = replica"))
            await session.execute(
                text(
                    "UPDATE qrza.outbox_events SET published_at = now() WHERE published_at IS NULL"
                )
            )
        async with admin_engine.connect() as conn:
            autocommit = await conn.execution_options(isolation_level="AUTOCOMMIT")
            await autocommit.execute(text("VACUUM ANALYZE"))
            totals = (
                await autocommit.execute(
                    text(
                        "SELECT (SELECT count(*) FROM qrza.users),"
                        " (SELECT count(*) FROM qrza.expenses)"
                    )
                )
            ).one()
    finally:
        await admin_engine.dispose()
        await app_engine.dispose()
    contents = {"password": PASSWORD, "category_id": CATEGORY, "workspaces": workspaces}
    await asyncio.to_thread(manifest.write_text, json.dumps(contents, default=str))
    print(f"seeded {totals[0]} users and {totals[1]} expenses; app.ledger_mismatches: none")


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed the load-test database")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--workspaces", type=int, default=WORKSPACES)
    args = parser.parse_args()
    check_target(
        os.environ.get("QRZA_ENVIRONMENT"),
        os.environ.get("QRZA_DATABASE_URL"),
        os.environ.get("QRZA_DATABASE_ADMIN_URL"),
    )
    settings = Settings(environment=Environment(os.environ["QRZA_ENVIRONMENT"]))
    asyncio.run(seed(settings, args.manifest, args.workspaces))


if __name__ == "__main__":
    main()
