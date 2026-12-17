"""Cross-tenant isolation, proven for every table in schema qrza (SAD 4.2, DB design 9).

The catalog tests pin the settings RLS depends on. The two-tenant tests build the
same world in workspaces A and B, then look at every table the catalog lists, so a
table added later is covered without touching this file, unless it has no
workspace_id: then every test here fails until it is added to OWNERSHIP.
"""

import uuid
from dataclasses import dataclass, replace
from secrets import token_bytes
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from qrza.core.db import TenantContext, tenant_session

from .helpers import (
    FOOD,
    Draft,
    Sessions,
    add_member,
    add_participant,
    exec_sql,
    make_group,
    make_user,
    make_workspace,
    post_expense,
    revise,
    run,
    settle,
)

pytestmark = pytest.mark.integration

APP_ROLES = ("qrza_app", "qrza_readonly")

# Tables in qrza that hold no tenant data and so have no RLS and no policy. The
# app roles must hold no privilege at all on them (checked below).
NO_RLS = {
    "alembic_version": "Alembic's bookkeeping; only the migrator reads or writes it.",
}

# Privileges qrza_app never needs: deleting or truncating would rewrite history,
# REFERENCES and TRIGGER reach past RLS. (table, privilege) -> reason, if one ever must.
FORBIDDEN_APP_PRIVILEGES = ("DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")
APP_PRIVILEGE_ALLOWLIST: dict[tuple[str, str], str] = {}

# Errors that mean "refused": RLS or privilege (42501), a guard's generic
# 'not found' (P0002), a composite tenant key (23503), a guard's check (23514).
REFUSED = {"42501", "P0002", "23503", "23514"}


@dataclass(frozen=True)
class Ownership:
    """Which rows of a table belong to a tenant, as SQL over :ws, :users and :me."""

    rows: str
    # Rows of their own tenant that a user sees by design with no or another
    # workspace in context (their profile, sign-ins, workspace list).
    own: str | None = None


WORKSPACE_ROWS = Ownership("workspace_id = :ws")

# Tables whose rows are not found by workspace_id alone. Every other table must
# have a workspace_id column, or it fails these tests until it is added here.
OWNERSHIP = {
    "users": Ownership("id = ANY(:users)", own="true"),  # co-members' profiles
    "auth_identities": Ownership("user_id = ANY(:users)", own="user_id = :me"),
    "auth_sessions": Ownership("user_id = ANY(:users)", own="user_id = :me"),
    "auth_tokens": Ownership("user_id = ANY(:users)", own="user_id = :me"),
    "workspaces": Ownership("id = :ws", own="true"),  # "my workspaces" needs no context
    "workspace_members": Ownership("workspace_id = :ws", own="user_id = :me"),
}


async def catalog(seed: AsyncEngine, sql: str, **params: Any) -> list[Any]:
    async with seed.connect() as conn:
        return list((await conn.execute(text(sql), params)).all())


async def tenant_tables(seed: AsyncEngine) -> dict[str, Ownership]:
    """Every RLS table in qrza, classified; an unknown shape fails loudly."""
    rows = await catalog(
        seed,
        "SELECT c.relname, array_agg(a.attname::text) AS columns FROM pg_class c"
        " JOIN pg_namespace n ON n.oid = c.relnamespace"
        " JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped"
        " WHERE n.nspname = 'qrza' AND c.relkind IN ('r', 'p') GROUP BY c.relname",
    )
    tables = {}
    for row in rows:
        if row.relname in NO_RLS:
            continue
        if row.relname in OWNERSHIP:
            tables[row.relname] = OWNERSHIP[row.relname]
        elif "workspace_id" in row.columns:
            tables[row.relname] = WORKSPACE_ROWS
        else:
            pytest.fail(
                f"qrza.{row.relname} has no workspace_id: add it to OWNERSHIP in"
                f" {__name__} so its isolation is tested"
            )
    return tables


def sqlstate(error: DBAPIError) -> str | None:
    return getattr(error.orig, "sqlstate", None)


# ---------------------------------------------------------------- catalog


async def test_every_table_forces_rls_and_has_a_policy(seed: AsyncEngine) -> None:
    rows = await catalog(
        seed,
        "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity,"
        " (SELECT count(*) FROM pg_policy p WHERE p.polrelid = c.oid) AS policies,"
        " (SELECT array_agg(r) FROM unnest(CAST(:roles AS text[])) r"
        "  WHERE has_table_privilege(r, c.oid,"
        "   'SELECT, INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER')"
        "  OR has_any_column_privilege(r, c.oid, 'SELECT, INSERT, UPDATE, REFERENCES'))"
        " AS app_access"
        " FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
        " WHERE n.nspname = 'qrza' AND c.relkind IN ('r', 'p')",
        roles=list(APP_ROLES),
    )
    assert set(NO_RLS) <= {r.relname for r in rows}, "NO_RLS names a table that is gone"
    for r in rows:
        if r.relname in NO_RLS:
            assert r.app_access is None, f"{r.app_access} can reach qrza.{r.relname}"
        else:
            assert (r.relrowsecurity, r.relforcerowsecurity) == (True, True), r.relname
            assert r.policies > 0, f"qrza.{r.relname} has RLS but no policy"


async def test_app_role_cannot_delete_or_reach_past_rls(seed: AsyncEngine) -> None:
    rows = await catalog(
        seed,
        "SELECT c.relname, p.privilege FROM pg_class c"
        " JOIN pg_namespace n ON n.oid = c.relnamespace"
        " CROSS JOIN unnest(CAST(:privileges AS text[])) p(privilege)"
        " WHERE n.nspname = 'qrza' AND c.relkind IN ('r', 'p')"
        " AND (has_table_privilege('qrza_app', c.oid, p.privilege)"
        "  OR (p.privilege = 'REFERENCES'"
        "      AND has_any_column_privilege('qrza_app', c.oid, 'REFERENCES')))",
        privileges=list(FORBIDDEN_APP_PRIVILEGES),
    )
    granted = {(r.relname, r.privilege) for r in rows}
    assert granted - set(APP_PRIVILEGE_ALLOWLIST) == set()


async def test_readonly_and_policy_roles_cannot_write(seed: AsyncEngine) -> None:
    rows = await catalog(
        seed,
        "SELECT r.role, c.relname FROM pg_class c"
        " JOIN pg_namespace n ON n.oid = c.relnamespace"
        " CROSS JOIN unnest(ARRAY['qrza_readonly', 'qrza_policy']) r(role)"
        " WHERE n.nspname = 'qrza' AND c.relkind IN ('r', 'p')"
        " AND (has_table_privilege(r.role, c.oid, 'INSERT, UPDATE, DELETE, TRUNCATE, TRIGGER')"
        "  OR has_any_column_privilege(r.role, c.oid, 'INSERT, UPDATE, REFERENCES'))",
    )
    assert rows == []


@pytest.mark.parametrize("role", APP_ROLES)
async def test_app_roles_cannot_bypass_rls(seed: AsyncEngine, role: str) -> None:
    rows = await catalog(
        seed,
        "SELECT r.rolname FROM pg_roles r WHERE pg_has_role(:role, r.oid, 'MEMBER')"
        " AND (r.rolsuper OR r.rolbypassrls"
        "      OR r.rolname IN ('qrza_owner', 'qrza_policy', 'qrza_migrator'))",
        role=role,
    )
    assert rows == []


async def test_definer_functions_belong_to_the_policy_role(seed: AsyncEngine) -> None:
    rows = await catalog(
        seed,
        "SELECT p.oid::regprocedure::text AS fn, pg_get_userbyid(p.proowner) AS owner,"
        " (SELECT c FROM unnest(p.proconfig) c WHERE c LIKE 'search\\_path=%') AS path"
        " FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace"
        " WHERE n.nspname = 'app' AND p.prosecdef",
    )
    assert rows, "expected SECURITY DEFINER helpers in schema app"
    for r in rows:
        assert r.owner == "qrza_policy", f"{r.fn} is owned by {r.owner}"
        assert r.path is not None, f"{r.fn} does not pin its search_path"
        assert "public" not in r.path and "$user" not in r.path, f"{r.fn}: {r.path}"


async def test_public_cannot_execute_app_functions(seed: AsyncEngine) -> None:
    rows = await catalog(
        seed,
        "SELECT p.oid::regprocedure::text AS fn FROM pg_proc p"
        " JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'app'"
        " AND EXISTS (SELECT 1 FROM aclexplode(coalesce(p.proacl, acldefault('f', p.proowner)))"
        "             a WHERE a.grantee = 0 AND a.privilege_type = 'EXECUTE')",
    )
    assert rows == []


async def test_no_view_reads_past_rls(seed: AsyncEngine) -> None:
    """A view runs as its owner, so only security_invoker views may exist."""
    rows = await catalog(
        seed,
        "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
        " WHERE n.nspname IN ('qrza', 'app') AND (c.relkind = 'm' OR (c.relkind = 'v'"
        " AND NOT coalesce('security_invoker=true' = ANY (c.reloptions), false)))",
    )
    assert rows == []


# ---------------------------------------------------------------- two tenants


NIL = uuid.UUID(int=0)  # filled in by build_tenant()


@dataclass
class Tenant:
    ws: uuid.UUID
    group: uuid.UUID
    owner: uuid.UUID
    ali: uuid.UUID
    sara: uuid.UUID
    expense: uuid.UUID = NIL
    revision: uuid.UUID = NIL
    debt: uuid.UUID = NIL

    def params(self, me: uuid.UUID | None = None) -> dict[str, Any]:
        return {"ws": self.ws, "users": [self.owner, self.ali, self.sara], "me": me}


OWN_ROWS = (
    "INSERT INTO qrza.auth_identities (id, user_id, provider, provider_subject)"
    " VALUES (gen_random_uuid(), :me, 'google', gen_random_uuid()::text)",
    "INSERT INTO qrza.auth_sessions (id, user_id, family_id, refresh_token_hash, expires_at)"
    " VALUES (gen_random_uuid(), :me, gen_random_uuid(), :hash, now() + interval '1 day')",
    "INSERT INTO qrza.auth_tokens (id, user_id, purpose, token_hash, expires_at) VALUES"
    " (gen_random_uuid(), :me, 'email_verification', :hash, now() + interval '1 day')",
)
OWNER_ROWS = (
    "INSERT INTO qrza.categories (id, workspace_id, name, icon, color, created_by)"
    " VALUES (gen_random_uuid(), :ws, 'Chai', 'cup', '#123456', :me)",
    "INSERT INTO qrza.workspace_invitations (id, workspace_id, kind, email, token_hash, role,"
    " max_uses, expires_at, created_by) VALUES (gen_random_uuid(), :ws, 'email',"
    " 'guest-' || gen_random_uuid() || '@example.test', :hash, 'member', 1,"
    " now() + interval '7 days', :me)",
    "INSERT INTO qrza.ownership_transfers (id, workspace_id, from_user_id, to_user_id,"
    " expires_at) VALUES (gen_random_uuid(), :ws, :me, :ali, now() + interval '7 days')",
)


def even_split(t: Tenant, each: str) -> Draft:
    """The owner pays for three; Ali and Sara owe the owner a share each."""
    total = f"{3 * float(each):.2f}"
    return Draft(
        amount=total,
        payers={t.owner: total},
        shares={t.owner: each, t.ali: each, t.sara: each},
        debts=[(t.ali, t.owner, each), (t.sara, t.owner, each)],
    )


async def build_tenant(sessions: Sessions, seed: AsyncEngine) -> Tenant:
    """A workspace with a row in every table: members, a group, a custom category,
    invitations, a pending transfer, sign-ins, a partly settled expense and an edited one."""
    owner, ali, sara = [await make_user(sessions) for _ in range(3)]
    ws = await make_workspace(sessions, owner)
    for who in (ali, sara):
        await add_member(seed, ws, owner, who, "member")
    group = await make_group(sessions, ws, owner)
    for who in (ali, sara):
        await add_participant(sessions, owner, ws, group, who)
    t = Tenant(ws, group, owner, ali, sara)

    for me in (owner, ali):
        async with tenant_session(sessions, TenantContext(user_id=me)) as s:
            for sql in OWN_ROWS:
                await exec_sql(s, sql, me=me, hash=token_bytes(32))
    async with tenant_session(sessions, TenantContext(user_id=owner, workspace_id=ws)) as s:
        for sql in OWNER_ROWS:
            await exec_sql(s, sql, ws=ws, me=owner, ali=ali, hash=token_bytes(32))
    async with seed.begin() as conn:  # qrza_app has no INSERT on group_invitations yet
        await conn.execute(
            text(
                "INSERT INTO qrza.group_invitations (id, workspace_id, group_id, invitee_email,"
                " token_hash, expires_at, created_by) VALUES (gen_random_uuid(), :ws, :g,"
                " 'friend@example.test', :hash, now() + interval '7 days', :me)"
            ),
            {"ws": ws, "g": group, "me": owner, "hash": token_bytes(32)},
        )

    t.expense = await post_expense(sessions, t, owner, even_split(t, "100.00"))
    [debt] = await run(
        sessions,
        "SELECT d.id, d.debtor_user_id, d.creditor_user_id, d.origin_revision_id"
        " FROM qrza.debts d WHERE d.expense_id = :e AND d.debtor_user_id = :ali",
        user=ali,
        workspace=ws,
        e=t.expense,
        ali=ali,
    )
    t.debt, t.revision = debt.id, debt.origin_revision_id
    await settle(sessions, t, ali, debt, "40.00")
    edited = await post_expense(sessions, t, owner, even_split(t, "30.00"))
    await revise(sessions, t, owner, replace(even_split(t, "20.00"), expense_id=edited))
    return t


@pytest.fixture
async def world(app_sessions: Sessions, seed: AsyncEngine) -> dict[str, Tenant]:
    return {
        "a": await build_tenant(app_sessions, seed),
        "b": await build_tenant(app_sessions, seed),
    }


async def count_rows(
    sessions: Sessions,
    tables: dict[str, Ownership],
    tenant: Tenant,
    context: TenantContext,
    *,
    exempt_own: bool = False,
) -> dict[str, int]:
    """How many of tenant's rows the context sees, per table."""
    counts = {}
    async with tenant_session(sessions, context) as s:
        for table, owned in sorted(tables.items()):
            where = owned.rows
            if exempt_own and owned.own:
                where = f"({where}) AND NOT ({owned.own})"
            result = await s.execute(
                text(f"SELECT count(*) FROM qrza.{table} WHERE {where}"),  # noqa: S608
                tenant.params(context.user_id),
            )
            counts[table] = result.scalar_one()
    return counts


async def test_every_table_has_rows_for_each_tenant(
    app_sessions: Sessions, seed: AsyncEngine, world: dict[str, Tenant]
) -> None:
    """Guards the tests below against passing on empty tables."""
    tables = await tenant_tables(seed)
    for t in world.values():
        async with seed.connect() as conn:
            for table, owned in tables.items():
                found = await conn.scalar(
                    text(f"SELECT count(*) FROM qrza.{table} WHERE {owned.rows}"),  # noqa: S608
                    t.params(t.owner),
                )
                assert found, f"build_tenant() writes no row to qrza.{table}: extend it"
        # And the owner, with oversight, sees all of them through RLS.
        own = await count_rows(
            app_sessions, tables, t, TenantContext(t.owner, t.ws, oversight=True)
        )
        assert [table for table, n in own.items() if n == 0] == []


# (acting user's tenant, workspace in context); None is no user / no workspace.
SCENARIOS = [
    ("b", "b"),  # another tenant, fully signed in
    ("a", "b"),  # A's owner names B's workspace
    ("b", "a"),  # B's owner names A's workspace
    ("a", None),  # signed in, no workspace
    (None, "a"),  # a workspace but nobody
    (None, None),  # no context at all
]


@pytest.mark.parametrize(("actor", "workspace"), SCENARIOS)
async def test_no_tenant_rows_are_visible_across_tenants(
    app_sessions: Sessions,
    seed: AsyncEngine,
    world: dict[str, Tenant],
    actor: str | None,
    workspace: str | None,
) -> None:
    tables = await tenant_tables(seed)
    context = TenantContext(
        user_id=world[actor].owner if actor else None,
        workspace_id=world[workspace].ws if workspace else None,
        oversight=True,
    )
    for name, tenant in world.items():
        if (actor, workspace) == (name, name):
            continue  # their own workspace: test_every_table_has_rows_for_each_tenant
        seen = await count_rows(app_sessions, tables, tenant, context, exempt_own=actor == name)
        leaks = {table: n for table, n in seen.items() if n}
        assert leaks == {}, f"tenant {name}'s rows visible to {actor} in {workspace}"


@pytest.mark.parametrize("workspace", ["b", "a"])
async def test_other_tenant_cannot_update(
    app_sessions: Sessions, seed: AsyncEngine, world: dict[str, Tenant], workspace: str
) -> None:
    """B's owner touches each of A's rows with a no-op UPDATE: 0 rows, or refused."""
    tables = await tenant_tables(seed)
    columns = dict(
        await catalog(
            seed,
            "SELECT c.relname, (SELECT a.attname FROM pg_attribute a WHERE a.attrelid = c.oid"
            " AND a.attnum > 0 AND NOT a.attisdropped ORDER BY"
            " has_column_privilege('qrza_app', c.oid, a.attnum, 'SELECT')"
            " AND has_column_privilege('qrza_app', c.oid, a.attnum, 'UPDATE') DESC, a.attnum"
            " LIMIT 1) FROM pg_class c"
            " JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'qrza'",
        )
    )
    a, b = world["a"], world["b"]
    outcomes = {}
    for table, owned in tables.items():
        column = columns[table]  # one qrza_app may read and update, if any
        try:
            rows = await run(
                app_sessions,
                f"UPDATE qrza.{table} SET {column} = {column} WHERE {owned.rows} RETURNING 1",  # noqa: S608
                user=b.owner,
                workspace=world[workspace].ws,
                oversight=True,
                **a.params(b.owner),
            )
            outcomes[table] = f"{len(rows)} rows"
        except DBAPIError as error:
            outcomes[table] = "refused" if sqlstate(error) in REFUSED else str(error.orig)
    assert {t: o for t, o in outcomes.items() if o not in ("0 rows", "refused")} == {}


# Writes into A's workspace or under A's parents. The flag says whether the row
# names a parent of A, so pointing it at B's own workspace must still fail.
INSERTS = {
    "workspace_members": (
        "INSERT INTO qrza.workspace_members (workspace_id, user_id, role, joined_via)"
        " VALUES (:ws, :me, 'owner', 'created')",
        False,
    ),
    "groups": (
        "INSERT INTO qrza.groups (id, workspace_id, name, created_by)"
        " VALUES (gen_random_uuid(), :ws, 'Leak', :me)",
        False,
    ),
    "categories": (
        "INSERT INTO qrza.categories (id, workspace_id, name, icon, color, created_by)"
        " VALUES (gen_random_uuid(), :ws, 'Leak', 'leak', '#000000', :me)",
        False,
    ),
    "group_participants": (
        "INSERT INTO qrza.group_participants (workspace_id, group_id, user_id,"
        " participant_type, added_by, joined_via) VALUES (:ws, :g, :me, 'member', :me, 'direct')",
        True,
    ),
    "expenses": (
        "INSERT INTO qrza.expenses (id, workspace_id, group_id, title, amount, currency,"
        " category_id, expense_date, split_method, created_by) VALUES (gen_random_uuid(),"
        " :ws, :g, 'Leak', 1, 'PKR', :cat, '2026-12-18', 'exact', :me)",
        True,
    ),
    "expense_revisions": (
        "INSERT INTO qrza.expense_revisions (id, workspace_id, expense_id, revision_no, kind,"
        " title, amount, currency, category_id, expense_date, split_method, created_by)"
        " VALUES (gen_random_uuid(), :ws, :e, 7, 'edit', 'Leak', 1, 'PKR', :cat, '2026-12-18',"
        " 'exact', :me)",
        True,
    ),
    "debts": (
        "INSERT INTO qrza.debts (id, workspace_id, group_id, expense_id, origin_revision_id,"
        " debtor_user_id, creditor_user_id, currency, original_amount, current_amount,"
        " outstanding_amount) VALUES (gen_random_uuid(), :ws, :g, :e, :r, :victim, :me, 'PKR',"
        " 1, 0, 0)",
        True,
    ),
    "settlements": (
        "INSERT INTO qrza.settlements (id, workspace_id, group_id, debt_id, payer_user_id,"
        " recipient_user_id, recorded_by, amount, currency, method, policy_applied, status,"
        " idempotency_key) VALUES (gen_random_uuid(), :ws, :g, :d, :me, :victim, :me, 1, 'PKR',"
        " 'cash', 'automatic', 'completed', gen_random_uuid()::text)",
        True,
    ),
    "debt_ledger_entries": (
        "INSERT INTO qrza.debt_ledger_entries (workspace_id, debt_id, entry_type, amount,"
        " outstanding_after, actor_user_id) VALUES (:ws, :d, 'write_off', -1, 0, :me)",
        True,
    ),
}
INSERT_CASES = [
    pytest.param(table, context, ws, id=f"{table}-context_{context}-row_{ws}")
    for table, (_, has_parent) in INSERTS.items()
    for context, ws in (("b", "a"), ("a", "a"), ("b", "b"))
    if has_parent or ws == "a"
]


@pytest.mark.parametrize(("table", "context", "ws"), INSERT_CASES)
async def test_other_tenant_cannot_insert_into_a(
    app_sessions: Sessions, world: dict[str, Tenant], table: str, context: str, ws: str
) -> None:
    a, b = world["a"], world["b"]
    with pytest.raises(DBAPIError) as caught:
        await run(
            app_sessions,
            INSERTS[table][0],
            user=b.owner,
            workspace=world[context].ws,
            oversight=True,
            ws=world[ws].ws,
            g=a.group,
            e=a.expense,
            r=a.revision,
            d=a.debt,
            victim=a.owner,
            me=b.owner,
            cat=FOOD,
        )
    assert sqlstate(caught.value) in REFUSED, caught.value.orig
