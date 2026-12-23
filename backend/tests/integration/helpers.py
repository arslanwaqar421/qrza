"""Shared setup for the row-level security tests. Assertions always run as qrza_app."""

import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Protocol

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from qrza.core.config import Environment, Settings
from qrza.core.db import TenantContext, tenant_session

Sessions = async_sessionmaker[AsyncSession]


async def run(
    sessions: Sessions,
    sql: str,
    user: uuid.UUID | None = None,
    workspace: uuid.UUID | None = None,
    oversight: bool = False,
    **params: Any,
) -> list[Row[Any]]:
    context = TenantContext(user_id=user, workspace_id=workspace, oversight=oversight)
    async with tenant_session(sessions, context) as s:
        result = await s.execute(text(sql), params)
        return list(result.all()) if result.returns_rows else []


_admin_engine: AsyncEngine | None = None


def _admin() -> AsyncEngine:
    global _admin_engine  # noqa: PLW0603 - one engine, a new connection per call
    if _admin_engine is None:
        url = Settings(environment=Environment.TEST).database_admin_url
        assert url, "QRZA_DATABASE_ADMIN_URL is needed for this test"
        _admin_engine = create_async_engine(url, poolclass=NullPool)
    return _admin_engine


async def mark_email_verified(user_id: uuid.UUID) -> None:
    """Setup only: stamp a user's email as verified, as the superuser with triggers
    off (the app verifies only with a mailed token). Creating a workspace needs it."""
    async with _admin().begin() as conn:
        await conn.execute(text("SET LOCAL session_replication_role = replica"))
        await conn.execute(
            text("UPDATE qrza.users SET email_verified_at = now() WHERE id = :id"), {"id": user_id}
        )


class OutboxQueue:
    """A ``DeliveryQueue`` that, at each nudge, records the deliveries the outbox
    gained since the last one, read as the superuser: ``batches`` per nudge and
    all of them in ``queued`` (notification, recipient). Call ``start`` first."""

    def __init__(self) -> None:
        self.batches: list[list[tuple[uuid.UUID, uuid.UUID]]] = []
        self.queued: list[tuple[uuid.UUID, uuid.UUID]] = []
        self._last = 0

    async def start(self) -> "OutboxQueue":
        async with _admin().connect() as conn:
            found = await conn.scalar(text("SELECT max(id) FROM qrza.outbox_events"))
        self._last = found or 0
        return self

    async def enqueue(self) -> None:
        async with _admin().connect() as conn:
            rows = (
                await conn.execute(
                    text(
                        "SELECT id, aggregate_id, user_id FROM qrza.outbox_events"
                        " WHERE id > :last ORDER BY id"
                    ),
                    {"last": self._last},
                )
            ).all()
        if rows:
            self._last = rows[-1].id
        batch = [(r.aggregate_id, r.user_id) for r in rows]
        self.batches.append(batch)
        self.queued.extend(batch)


async def make_user(sessions: Sessions, password_hash: str | None = None) -> uuid.UUID:
    user_id = uuid.uuid4()
    await run(
        sessions,
        "INSERT INTO users (id, email, display_name, password_hash)"
        " VALUES (:id, :email, 'Test User', :hash)",
        user=user_id,
        id=user_id,
        email=f"{user_id}@example.test",
        hash=password_hash,
    )
    return user_id


async def make_workspace(
    sessions: Sessions, owner: uuid.UUID, *, oversight: bool = True
) -> uuid.UUID:
    """An organization workspace with its Owner. Oversight is switched on unless
    asked otherwise, so the RLS tests that read with ``oversight=True`` reach the
    oversight path; test_audit_api covers it switched off."""
    workspace_id = uuid.uuid4()
    async with tenant_session(sessions, TenantContext(user_id=owner)) as s:
        await s.execute(
            text(
                "INSERT INTO workspaces (id, type, name, owner_user_id, created_by,"
                " oversight_enabled) VALUES (:id, 'organization', 'Flat 4B', :owner, :owner,"
                " :oversight)"
            ),
            {"id": workspace_id, "owner": owner, "oversight": oversight},
        )
        await s.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role, joined_via)"
                " VALUES (:ws, :owner, 'owner', 'created')"
            ),
            {"ws": workspace_id, "owner": owner},
        )
    return workspace_id


async def add_member(
    seed: AsyncEngine, workspace: uuid.UUID, by: uuid.UUID, user: uuid.UUID, role: str
) -> None:
    """Stand-in for invitation acceptance, which comes with its own feature."""
    async with seed.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO qrza.workspace_members (workspace_id, user_id, role, joined_via,"
                " invited_by) VALUES (:ws, :user, :role, 'email_invitation', :by)"
            ),
            {"ws": workspace, "user": user, "role": role, "by": by},
        )


async def make_group(
    sessions: Sessions, workspace: uuid.UUID, creator: uuid.UUID, name: str = "Trip"
) -> uuid.UUID:
    """Create a group and add its creator, the way the API will."""
    group_id = uuid.uuid4()
    await run(
        sessions,
        "INSERT INTO groups (id, workspace_id, name, created_by) VALUES (:id, :ws, :name, :me)",
        user=creator,
        workspace=workspace,
        id=group_id,
        ws=workspace,
        name=name,
        me=creator,
    )
    await run(
        sessions,
        "INSERT INTO group_participants (workspace_id, group_id, user_id, participant_type,"
        " added_by, joined_via) VALUES (:ws, :g, :me, 'member', :me, 'creator')",
        user=creator,
        workspace=workspace,
        ws=workspace,
        g=group_id,
        me=creator,
    )
    return group_id


async def add_participant(
    sessions: Sessions, by: uuid.UUID, workspace: uuid.UUID, group: uuid.UUID, who: uuid.UUID
) -> None:
    await run(
        sessions,
        "INSERT INTO group_participants (workspace_id, group_id, user_id, participant_type,"
        " added_by, joined_via) VALUES (:ws, :g, :who, 'member', :by, 'direct')",
        user=by,
        workspace=workspace,
        ws=workspace,
        g=group,
        who=who,
        by=by,
    )


# ---------------------------------------------------------------- ledger


class GroupScope(Protocol):
    """Anything that names a workspace and one of its groups."""

    ws: uuid.UUID
    group: uuid.UUID


# Deterministic id of the "Food & Dining" system category (migration 0004).
FOOD = uuid.uuid5(uuid.UUID("6f1d3c52-6b0e-4a43-9a51-6a2b8f0c4e11"), "Food & Dining")


@dataclass
class Draft:
    amount: str
    payers: dict[uuid.UUID, str]
    shares: dict[uuid.UUID, str]
    debts: list[tuple[uuid.UUID, uuid.UUID, str]]
    currency: str = "PKR"
    expense_id: uuid.UUID = field(default_factory=uuid.uuid4)


async def exec_sql(s: AsyncSession, sql: str, **params: Any) -> None:
    await s.execute(text(sql), params)


async def write_revision(
    s: AsyncSession,
    team: GroupScope,
    by: uuid.UUID,
    draft: Draft,
    *,
    revision_no: int,
    kind: str,
    reason: str | None = None,
) -> uuid.UUID:
    revision_id = uuid.uuid4()
    await exec_sql(
        s,
        "INSERT INTO expense_revisions (id, workspace_id, expense_id, revision_no, kind, title,"
        " amount, currency, category_id, expense_date, split_method, reason, created_by)"
        " VALUES (:id, :ws, :e, :no, :kind, 'Dinner', :amount, :cur, :cat, '2026-12-18',"
        " 'exact', :reason, :me)",
        id=revision_id,
        ws=team.ws,
        e=draft.expense_id,
        no=revision_no,
        kind=kind,
        amount=Decimal(draft.amount),
        cur=draft.currency,
        cat=FOOD,
        reason=reason,
        me=by,
    )
    for user, amount in draft.payers.items():
        await exec_sql(
            s,
            "INSERT INTO expense_payers (workspace_id, revision_id, user_id, amount)"
            " VALUES (:ws, :r, :u, :a)",
            ws=team.ws,
            r=revision_id,
            u=user,
            a=Decimal(amount),
        )
    for position, (user, amount) in enumerate(draft.shares.items()):
        await exec_sql(
            s,
            "INSERT INTO expense_splits (workspace_id, revision_id, user_id, position,"
            " input_exact, share_amount) VALUES (:ws, :r, :u, :p, :a, :a)",
            ws=team.ws,
            r=revision_id,
            u=user,
            p=position,
            a=Decimal(amount),
        )
    for debtor, creditor, amount in draft.debts:
        await exec_sql(
            s,
            "INSERT INTO debts (id, workspace_id, group_id, expense_id, origin_revision_id,"
            " debtor_user_id, creditor_user_id, currency, original_amount,"
            " current_amount, outstanding_amount)"
            " VALUES (:id, :ws, :g, :e, :r, :d, :c, :cur, :a, 0, 0)",
            id=uuid.uuid4(),
            ws=team.ws,
            g=team.group,
            e=draft.expense_id,
            r=revision_id,
            d=debtor,
            c=creditor,
            cur=draft.currency,
            a=Decimal(amount),
        )
    return revision_id


async def post_expense(
    sessions: Sessions, team: GroupScope, by: uuid.UUID, draft: Draft
) -> uuid.UUID:
    """Write an expense, revision 1, payers, splits and debts in one transaction."""
    async with tenant_session(sessions, TenantContext(user_id=by, workspace_id=team.ws)) as s:
        await exec_sql(
            s,
            "INSERT INTO expenses (id, workspace_id, group_id, title, amount, currency,"
            " category_id, expense_date, split_method, created_by)"
            " VALUES (:id, :ws, :g, 'Dinner', :amount, :cur, :cat, '2026-12-18', 'exact', :me)",
            id=draft.expense_id,
            ws=team.ws,
            g=team.group,
            amount=Decimal(draft.amount),
            cur=draft.currency,
            cat=FOOD,
            me=by,
        )
        await write_revision(s, team, by, draft, revision_no=1, kind="original")
    return draft.expense_id


async def revise(
    sessions: Sessions,
    team: GroupScope,
    by: uuid.UUID,
    draft: Draft,
    *,
    kind: str = "edit",
    reason: str | None = None,
    adjust: bool = True,
    supersede: bool = True,
) -> uuid.UUID:
    """Write the next revision: supersede every live debt and post the new ones."""
    async with tenant_session(sessions, TenantContext(user_id=by, workspace_id=team.ws)) as s:
        current = (
            await s.execute(
                text(
                    "SELECT r.id, r.revision_no FROM expense_revisions r"
                    " JOIN expenses e ON e.id = r.expense_id"
                    " AND r.revision_no = e.current_revision_no WHERE e.id = :e"
                ),
                {"e": draft.expense_id},
            )
        ).one()
        new = await write_revision(
            s, team, by, draft, revision_no=current.revision_no + 1, kind=kind, reason=reason
        )
        adjustment = uuid.uuid4()
        if adjust:
            await exec_sql(
                s,
                "INSERT INTO expense_adjustments (id, workspace_id, expense_id, from_revision_id,"
                " to_revision_id, kind, reason, created_by)"
                " VALUES (:id, :ws, :e, :f, :t, :kind, :reason, :me)",
                id=adjustment,
                ws=team.ws,
                e=draft.expense_id,
                f=current.id,
                t=new,
                kind=kind,
                reason=reason,
                me=by,
            )
        live = (
            await s.execute(
                text(
                    "SELECT id, outstanding_amount FROM debts"
                    " WHERE origin_revision_id = :r AND status <> 'superseded'"
                ),
                {"r": current.id},
            )
        ).all()
        for debt in live if adjust and supersede else []:
            await exec_sql(
                s,
                SUPERSEDE,
                ws=team.ws,
                d=debt.id,
                a=-debt.outstanding_amount,
                adj=adjustment,
                me=by,
            )
        await exec_sql(
            s,
            "UPDATE expenses SET current_revision_no = :no WHERE id = :e",
            no=current.revision_no + 1,
            e=draft.expense_id,
        )
    return new


SUPERSEDE = (
    "INSERT INTO debt_ledger_entries (workspace_id, debt_id, entry_type, amount,"
    " outstanding_after, expense_adjustment_id, actor_user_id)"
    " VALUES (:ws, :d, 'supersede', :a, 0, :adj, :me)"
)


async def settle(
    sessions: Sessions,
    team: GroupScope,
    by: uuid.UUID,
    debt: Any,
    amount: str,
    *,
    key: str | None = None,
) -> Any:
    rows = await run(
        sessions,
        "INSERT INTO settlements (id, workspace_id, group_id, debt_id, payer_user_id,"
        " recipient_user_id, recorded_by, amount, currency, method, policy_applied, status,"
        " idempotency_key) VALUES (:id, :ws, :g, :d, :payer, :recipient, :me, :a, 'PKR',"
        " 'jazzcash', 'automatic', 'completed', :key) RETURNING id, status",
        user=by,
        workspace=team.ws,
        id=uuid.uuid4(),
        ws=team.ws,
        g=team.group,
        d=debt.id,
        payer=debt.debtor_user_id,
        recipient=debt.creditor_user_id,
        me=by,
        a=Decimal(amount),
        key=key or str(uuid.uuid4()),
    )
    return rows[0]


# ---------------------------------------------------------------- files


async def ready_file(
    s: AsyncSession, workspace: uuid.UUID, purpose: str = "expense_receipt"
) -> uuid.UUID:
    """Upload, complete and mark ready a file as the session's user, the way the
    worker's check does (the session must already carry the tenant context)."""
    file_id = (
        await s.execute(
            text(
                "INSERT INTO qrza.files (workspace_id, purpose, content_type, size_bytes)"
                " VALUES (:ws, :purpose, 'image/png', 100) RETURNING id"
            ),
            {"ws": workspace, "purpose": purpose},
        )
    ).scalar_one()
    await s.execute(
        text("UPDATE qrza.files SET status = 'uploaded' WHERE id = :id"), {"id": file_id}
    )
    await s.execute(text("SELECT set_config('app.file_check', 'on', true)"))
    await s.execute(
        text(
            "UPDATE qrza.files SET status = 'ready', actual_size_bytes = 100,"
            " sha256 = sha256('x') WHERE id = :id"
        ),
        {"id": file_id},
    )
    return uuid.UUID(str(file_id))
