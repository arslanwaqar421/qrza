"""Cross-tenant isolation, proven for every table in schema qrza (SAD 4.2, DB design 9).

The catalog tests pin the settings RLS depends on. The two-tenant tests build the
same world in workspaces A and B, then look at every table the catalog lists, so a
table added later is covered without touching this file, unless it has no
workspace_id: then every test here fails until it is added to OWNERSHIP. The
insert tests fail until a new table has an insert case.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from decimal import Decimal
from secrets import randbelow, token_bytes
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from qrza.core.db import TenantContext, apply_tenant_context, tenant_session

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
    ready_file,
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
# Platform reference data, the same for every tenant: RLS forced, readable by
# all, written only by migrations (test_reference_tables_are_read_only).
REFERENCE = {
    "payment_providers": "The banks and wallets accounts can be held at.",
}

# Privileges qrza_app never needs: deleting or truncating would rewrite history,
# REFERENCES and TRIGGER reach past RLS.
FORBIDDEN_APP_PRIVILEGES = ("DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")

# The only users columns the app roles may read, on any row (their own included:
# a user reads their own full profile through app.current_user_profile()).
PUBLIC_USER_COLUMNS = {"id", "display_name"}

# Every SECURITY DEFINER function the app roles may execute, and why. They run with
# RLS bypassed, so each answers only about the caller's own identity inside the
# current workspace, unless the reason says otherwise.
DEFINER_EXECUTE = {
    "app.user_avatar": (
        "The picture id beside a name: the caller's own, or that of someone who is or was in"
        " the current workspace, which the caller must be in too; no other column."
    ),
    "app.can_see_picture": (
        "GET /pictures/{id}, which names no workspace: whether the caller shares a workspace or"
        " group with the person, workspace or group showing this picture; true or false."
    ),
    "app.purge_unused_pictures": (
        "Clean-up: deletes only pictures of the current workspace that nothing has shown for a"
        " day, and returns their ids."
    ),
    "app.member_role": "Policies: the caller's own role in a workspace.",
    "app.workspace_is_unclaimed": "Policies: a workspace the caller made that nobody joined yet.",
    "app.shares_current_workspace": "users_select: both are members of the current workspace.",
    "app.is_active_member": "Insert checks: answers only inside a workspace the caller is in.",
    "app.is_group_participant": "Policies: the caller takes part in a group of this workspace.",
    "app.is_group_manager": "Policies: the caller may manage a group of this workspace.",
    "app.group_is_unclaimed": "Policies: a group the caller made that nobody joined yet.",
    "app.participates_in_workspace": "Policies: external participants read the categories.",
    "app.group_is_writable": "Policies and guards: a group of this workspace is not archived.",
    "app.workspace_is_writable": "Policies and guards: this workspace is not archived.",
    "app.group_profiles": "Co-participants' id and display_name, for groups the caller can see.",
    "app.workspace_file_bytes": (
        "Upload quota: one total of the current workspace's live file sizes, for its"
        " Owners, Admins and Members, and guests of its groups; no row or uploader."
    ),
    "app.workspace_currency": "One currency code, for the workspace's members and its guests.",
    "app.my_shared_groups": (
        "Only the caller's own groups as a guest: names, terms and their own net in each."
    ),
    "app.guest_since": "Policies: since when the caller takes part in a group here.",
    "app.current_user_profile": "The caller's own profile, which column privileges hide.",
    "app.workspace_invitation_preview": (
        "Before signing in: the workspace and inviter names, role, kind and expiry of a"
        " usable workspace invitation whose token the caller holds; no member data."
    ),
    "app.workspace_currency_locked": (
        "Settings: whether a workspace the caller is an active member of has any expense;"
        " true or false, nothing else."
    ),
    "app.membership_ended": (
        "Participant policies, from a trigger only: someone's membership of the current"
        " workspace has ended and the caller is them or an Owner or Admin there."
    ),
    "app.invitation_acceptable": (
        "Invitee policies: the invitation whose token the caller presented can still be"
        " accepted by them, in the current workspace."
    ),
    "app.invitation_accepted_now": (
        "Member policies: this transaction recorded the caller's acceptance of the presented"
        " invitation, with that role, kind and inviter."
    ),
    "app.group_invitation_for_token": (
        "Accepting a group invitation: the id and workspace of the invitation a token the"
        " caller holds names, before they take part; nothing else about it."
    ),
    "app.group_invitation_preview": (
        "Before signing in: the group, workspace and inviter names of a live group"
        " invitation whose token the caller holds; no member data."
    ),
    "app.group_invitation_open": (
        "Invitee policies: the group invitation whose token the caller presented can still"
        " be taken up, in the current workspace."
    ),
    "app.group_invitation_acceptable": (
        "Invitee policies: that invitation is addressed to the caller's verified email and"
        " they were not removed from the group since."
    ),
    "app.group_invitation_accepted_now": (
        "External participant policies: this transaction recorded the caller's acceptance of"
        " the presented invitation to that group."
    ),
    "app.workspace_member_email": (
        "Inviting, from the invitation guard only, for Owners and Admins of the current"
        " workspace: an email belongs to one of its active members."
    ),
    "app.is_external_participant": (
        "Inbox and delivery: the caller actively takes part in that group of that workspace"
        " as an external, so they see their own notifications about that group alone."
    ),
    "app.group_roster": (
        "Names and derived roles of a visible group's active participants, so an external"
        " participant sees the list members see."
    ),
    "app.group_lacks_manager": (
        "From a trigger only: a group of the current workspace has active participants and"
        " none of them manages it; true or false, nothing else."
    ),
    "app.is_handover_target": (
        "Handover policies, from the trigger that marked that group only: the person is the"
        " current workspace's active Owner and the group lacks a manager."
    ),
    "app.groups_to_check_for_handover": (
        "From a trigger only: ids of the current workspace's groups someone takes part in, or"
        " stopped taking part in during this transaction, to check for a manager."
    ),
    "app.lock_unmanaged_group": (
        "From a trigger only: locks a group of the current workspace and answers its Owner's"
        " id when it still lacks a manager, else NULL."
    ),
    "app.invitation_for_removed_member": (
        "From a trigger only: a pending email invitation of the current workspace is"
        " addressed to someone the caller, a manager there, removed in this transaction."
    ),
    # The two below take no context because they run before any user is known.
    "app.auth_user_for_login": (
        "Sign-in: returns the password hash for the email given, with no user context,"
        " because login needs it first. Never widen it to other columns or lookups."
    ),
    "app.auth_session_for_refresh": (
        "Token refresh: finds a session only by the hash of a refresh token the caller holds"
        " (its current token, or one it already used)."
    ),
    "app.workspace_invitation_for_token": (
        "Accepting: the id and workspace of the invitation a token the caller holds names,"
        " before they are a member; nothing else about it."
    ),
    "app.auth_token_owner": (
        "Email verification and password reset: the active user a live single-use token"
        " the caller holds belongs to, before any user is known; nothing else about it."
    ),
    "app.reactivation_ticket_owner": (
        "Reactivation: the deactivated user a live reactivation ticket the caller holds"
        " belongs to, before any user is known; nothing else about it."
    ),
    "app.user_is_deactivated": (
        "Member lists, participants and expense checks: whether the caller, or someone tied to"
        " the current workspace, has a deactivated account; a boolean, false for anyone else."
    ),
    "app.email_is_deactivated": (
        "Group invitations: the same boolean for the account behind an invitee's email, only"
        " for someone tied to the current workspace."
    ),
    "app.user_has_open_balances": (
        "Deactivation: whether the context user, and only them, owes or is owed on an open"
        " debt or is a party to a pending settlement in any workspace; a boolean."
    ),
    "app.auth_identity_owner": (
        "Google sign-in: the user a linked identity of a provider and subject belongs to,"
        " before any user is known; nothing else about it."
    ),
    "app.outbox_pending_recipients": (
        "The outbox relay, before any user is known: which recipients have events ready,"
        " ids only; their events are then claimed as them, under RLS."
    ),
    "app.cleanup_workspaces": (
        "The clean-up job, before any workspace is in context: which workspaces have dead"
        " rows to clean, ids only; each is then cleaned with it in context."
    ),
    "app.purge_read_notifications": (
        "The clean-up job (owned by qrza_janitor): deletes up to 1000 notifications of the"
        " current workspace read and over 90 days old; returns a count."
    ),
    "app.purge_abandoned_uploads": (
        "The clean-up job (qrza_janitor): deletes up to 1000 files of the current workspace"
        " still pending after their upload window; returns their object keys."
    ),
    "app.purge_expired_exports": (
        "The clean-up job (qrza_janitor): deletes up to 1000 ready exports of the current"
        " workspace past their expiry; returns their object keys."
    ),
    "app.purge_delivered_outbox": (
        "The clean-up job (qrza_janitor): deletes up to 1000 outbox events of the current"
        " workspace published over 7 days ago; returns a count."
    ),
    "app.due_recurring_expenses": (
        "The scheduler, before any user is known: the id, workspace and creator of each"
        " active recurring expense due by today; read-only, no other column. Each one is"
        " then posted as its creator, in its workspace, under RLS."
    ),
    "app.recurring_workspace_full": (
        "The recurring expense guard: whether the current workspace holds its most"
        " recurring expenses that have not ended; yes or no, nothing else."
    ),
    "app.owns_active_organization": (
        "Closing one's own account: whether the caller owns an active organization"
        " workspace; true or false, nothing else."
    ),
    "app.own_deletion_at": "Signing in: when the caller's own requested deletion takes effect.",
    "app.deletion_ticket_owner": (
        "Cancelling a deletion: the user a live cancellation ticket whose secret the caller"
        " holds belongs to; nothing else about them."
    ),
    "app.accounts_due_for_deletion": (
        "The anonymising job: ids of accounts whose deletion was requested 30 days ago."
    ),
    "app.anonymize_account": (
        "Erases one account, only if its deletion was requested 30 days ago and nothing is"
        " open; answers which of the three it was."
    ),
    "app.ledger_mismatches": (
        "The nightly reconciliation, with no user in context only: per kind of check,"
        " how many debts or revisions disagree with their ledger entries or totals and"
        " a sample of their ids; no amounts or other columns."
    ),
    "app.payment_account_key_usage": (
        "Key rotation, with no user in context only: how many payment accounts each"
        " encryption key id seals; counts, nothing else."
    ),
    "app.payment_accounts_to_reseal": (
        "The re-encryption job, with no user in context only: ids, key id and ciphertext"
        " of accounts not yet on the current key; the database never has the key."
    ),
    "app.reseal_payment_account": (
        "The re-encryption job (qrza_janitor), with no user in context only: swaps one"
        " account's ciphertext and key id if it still has the key it was read under."
    ),
}
# Reports have no user and never sign anyone in.
NOT_FOR_REPORTS = {
    "app.user_avatar",
    "app.can_see_picture",
    "app.purge_unused_pictures",
    "app.is_active_member",
    "app.workspace_file_bytes",
    "app.workspace_currency",
    "app.my_shared_groups",
    "app.guest_since",
    "app.group_lacks_manager",
    "app.is_handover_target",
    "app.groups_to_check_for_handover",
    "app.lock_unmanaged_group",
    "app.membership_ended",
    "app.invitation_acceptable",
    "app.invitation_accepted_now",
    "app.invitation_for_removed_member",
    "app.workspace_invitation_for_token",
    "app.group_invitation_for_token",
    "app.group_invitation_preview",
    "app.group_invitation_open",
    "app.group_invitation_acceptable",
    "app.group_invitation_accepted_now",
    "app.workspace_member_email",
    "app.group_roster",
    "app.is_external_participant",
    "app.current_user_profile",
    "app.workspace_currency_locked",
    "app.workspace_invitation_preview",
    "app.auth_user_for_login",
    "app.auth_session_for_refresh",
    "app.auth_token_owner",
    "app.auth_identity_owner",
    "app.reactivation_ticket_owner",
    "app.user_has_open_balances",
    "app.user_is_deactivated",
    "app.email_is_deactivated",
    "app.outbox_pending_recipients",
    "app.cleanup_workspaces",
    "app.ledger_mismatches",
    "app.payment_account_key_usage",
    "app.payment_accounts_to_reseal",
    "app.reseal_payment_account",
    "app.owns_active_organization",
    "app.own_deletion_at",
    "app.deletion_ticket_owner",
    "app.accounts_due_for_deletion",
    "app.anonymize_account",
    "app.purge_read_notifications",
    "app.purge_abandoned_uploads",
    "app.purge_expired_exports",
    "app.purge_delivered_outbox",
    "app.due_recurring_expenses",
    "app.recurring_workspace_full",
}


@dataclass(frozen=True)
class Ownership:
    """Which rows of a table belong to a tenant, as SQL over :ws, :users and :me."""

    rows: str
    # Rows of their own tenant that a user sees by design with no or another
    # workspace in context (their own profile, sign-ins, workspace list).
    own: str | None = None


WORKSPACE_ROWS = Ownership("workspace_id = :ws")

# Tables whose rows are not found by workspace_id alone. Every other table must
# have a workspace_id column, or it fails these tests until it is added here.
OWNERSHIP = {
    "users": Ownership("id = ANY(:users)", own="id = :me"),
    "auth_identities": Ownership("user_id = ANY(:users)", own="user_id = :me"),
    "auth_sessions": Ownership("user_id = ANY(:users)", own="user_id = :me"),
    "auth_refresh_tokens": Ownership("user_id = ANY(:users)", own="user_id = :me"),
    "auth_tokens": Ownership("user_id = ANY(:users)", own="user_id = :me"),
    "workspaces": Ownership("id = :ws", own="true"),  # "my workspaces" needs no context
    "workspace_members": Ownership("workspace_id = :ws", own="user_id = :me"),
    # Each user's own inbox, readable with no or any workspace in context.
    "notifications": Ownership("workspace_id = :ws", own="user_id = :me"),
    "notification_preferences": Ownership("user_id = ANY(:users)", own="user_id = :me"),
    "push_devices": Ownership("user_id = ANY(:users)", own="user_id = :me"),
    # A user's own accounts anywhere; another's only in a workspace where one owes them.
    "payment_accounts": Ownership("user_id = ANY(:users)", own="user_id = :me"),
    # Work queued for a recipient, theirs alone whatever workspace it is about.
    "outbox_events": Ownership("user_id = ANY(:users)", own="user_id = :me"),
}


async def catalog(seed: AsyncEngine, sql: str, **params: Any) -> list[Any]:
    async with seed.connect() as conn:
        return list((await conn.execute(text(sql), params)).all())


async def tenant_tables(seed: AsyncEngine, role: str = "qrza_app") -> dict[str, Ownership]:
    """Every RLS table in qrza that role may read at all, classified; an unknown
    shape fails loudly."""
    rows = await catalog(
        seed,
        "SELECT c.relname, array_agg(a.attname::text) AS columns,"
        " has_any_column_privilege(:role, c.oid, 'SELECT') AS readable FROM pg_class c"
        " JOIN pg_namespace n ON n.oid = c.relnamespace"
        " JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped"
        " WHERE n.nspname = 'qrza' AND c.relkind IN ('r', 'p') GROUP BY c.oid, c.relname",
        role=role,
    )
    tables = {}
    for row in rows:
        if row.relname in NO_RLS or row.relname in REFERENCE or not row.readable:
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


@pytest.mark.parametrize("table", sorted(REFERENCE))
async def test_reference_tables_are_read_only(seed: AsyncEngine, table: str) -> None:
    rows = await catalog(
        seed,
        "SELECT r AS role, has_table_privilege(r, c.oid, 'SELECT') AS reads,"
        " has_table_privilege(r, c.oid, 'INSERT, UPDATE, DELETE, TRUNCATE')"
        " OR has_any_column_privilege(r, c.oid, 'INSERT, UPDATE') AS writes"
        " FROM pg_class c CROSS JOIN unnest(CAST(:roles AS text[])) r"
        " WHERE c.oid = CAST(:table AS regclass)",
        roles=list(APP_ROLES),
        table=f"qrza.{table}",
    )
    assert [(r.role, r.reads, r.writes) for r in rows] == [
        (role, True, False) for role in APP_ROLES
    ]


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
    assert rows == []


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


async def test_the_janitor_writes_only_what_it_cleans_or_erases(seed: AsyncEngine) -> None:
    rows = await catalog(
        seed,
        "SELECT c.relname, has_table_privilege('qrza_janitor', c.oid, 'DELETE') AS deletes,"
        " has_table_privilege('qrza_janitor', c.oid, 'INSERT, UPDATE, TRUNCATE, TRIGGER')"
        " OR has_any_column_privilege('qrza_janitor', c.oid, 'INSERT, UPDATE, REFERENCES')"
        " AS writes"
        " FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
        " WHERE n.nspname = 'qrza' AND c.relkind IN ('r', 'p')",
    )
    assert {r.relname for r in rows if r.deletes} == JANITOR_DELETES
    # Column-level: people and invitations sent to them (0056), a payment account's
    # ciphertext (0066); never the ledger.
    assert {r.relname for r in rows if r.writes} == JANITOR_UPDATES
    [role] = await catalog(
        seed,
        "SELECT rolcanlogin, rolsuper, rolbypassrls,"
        " array(SELECT m.roleid::regrole::text FROM pg_auth_members m"
        "       WHERE m.member = r.oid) AS member_of,"
        " array(SELECT m.member::regrole::text || ':' || m.inherit_option::text"
        "       FROM pg_auth_members m WHERE m.roleid = r.oid) AS members"
        " FROM pg_roles r WHERE rolname = 'qrza_janitor'",
    )
    # Nobody logs in as it or holds its privileges; the owner may only hand it functions.
    assert (role.rolcanlogin, role.rolsuper, role.rolbypassrls) == (False, False, True)
    assert role.member_of == []
    assert role.members == ["qrza_owner:false"]


@pytest.mark.parametrize("role", APP_ROLES)
async def test_app_roles_read_only_public_user_columns(seed: AsyncEngine, role: str) -> None:
    rows = await catalog(
        seed,
        "SELECT a.attname::text AS name FROM pg_attribute a"
        " WHERE a.attrelid = 'qrza.users'::regclass AND a.attnum > 0 AND NOT a.attisdropped"
        " AND has_column_privilege(:role, a.attrelid, a.attnum, 'SELECT')",
        role=role,
    )
    assert {r.name for r in rows} == PUBLIC_USER_COLUMNS


@pytest.mark.parametrize("role", APP_ROLES)
async def test_app_roles_cannot_bypass_rls(seed: AsyncEngine, role: str) -> None:
    rows = await catalog(
        seed,
        "SELECT r.rolname FROM pg_roles r WHERE pg_has_role(:role, r.oid, 'MEMBER')"
        " AND (r.rolsuper OR r.rolbypassrls"
        "      OR r.rolname IN ('qrza_owner', 'qrza_policy', 'qrza_janitor', 'qrza_migrator'))",
        role=role,
    )
    assert rows == []


# The clean-up functions (migration 0046) belong to qrza_janitor, the one role that
# deletes; every other SECURITY DEFINER function to qrza_policy, which only reads.
JANITOR_FUNCTIONS = {
    "app.purge_unused_pictures(integer)",
    "app.purge_read_notifications(integer)",
    "app.purge_abandoned_uploads(integer)",
    "app.purge_expired_exports(integer)",
    "app.purge_delivered_outbox(integer)",
    "app.anonymize_account(uuid)",
    "app.reseal_payment_account(uuid,integer,integer,bytea,bytea)",
}

# What qrza_janitor may delete and update, and its only write privileges anywhere:
# cleaning up (0046), erasing a deleted account (0056), re-encrypting (0066).
JANITOR_DELETES = {
    "notifications",
    "files",
    "report_exports",
    "outbox_events",
    "push_devices",
    "auth_sessions",
    "auth_tokens",
    "auth_identities",
    "payment_accounts",
    "notification_preferences",
}
JANITOR_UPDATES = {"users", "workspace_invitations", "group_invitations", "payment_accounts"}


async def test_definer_functions_belong_to_the_policy_role(seed: AsyncEngine) -> None:
    rows = await catalog(
        seed,
        "SELECT p.oid::regprocedure::text AS fn, n.nspname,"
        " pg_get_userbyid(p.proowner) AS owner,"
        " (SELECT c FROM unnest(p.proconfig) c WHERE c LIKE 'search\\_path=%') AS path"
        " FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace"
        " WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')"
        " AND n.nspname NOT LIKE 'pg\\_toast%'"
        " AND p.prosecdef",
    )
    assert rows, "expected SECURITY DEFINER helpers in schema app"
    for r in rows:
        assert r.nspname == "app", f"{r.fn} is a SECURITY DEFINER function outside app"
        expected = "qrza_janitor" if r.fn in JANITOR_FUNCTIONS else "qrza_policy"
        assert r.owner == expected, f"{r.fn} is owned by {r.owner}"
        assert r.path is not None, f"{r.fn} does not pin its search_path"
        assert "public" not in r.path and "$user" not in r.path, f"{r.fn}: {r.path}"


@pytest.mark.parametrize("role", APP_ROLES)
async def test_app_roles_execute_only_allowlisted_definer_functions(
    seed: AsyncEngine, role: str
) -> None:
    rows = await catalog(
        seed,
        "SELECT n.nspname || '.' || p.proname AS fn FROM pg_proc p"
        " JOIN pg_namespace n ON n.oid = p.pronamespace"
        " WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')"
        " AND n.nspname NOT LIKE 'pg\\_toast%'"
        " AND p.prosecdef AND has_function_privilege(:role, p.oid, 'EXECUTE')",
        role=role,
    )
    allowed = set(DEFINER_EXECUTE)
    if role == "qrza_readonly":
        allowed -= NOT_FOR_REPORTS
    assert sorted(r.fn for r in rows) == sorted(allowed)


async def test_public_cannot_execute_our_functions(seed: AsyncEngine) -> None:
    """Functions of extensions (citext, pg_trgm in public) are left out: a superuser
    installs them, they run as the caller and citext needs them; the test above
    still catches any of them that is SECURITY DEFINER."""
    rows = await catalog(
        seed,
        "SELECT p.oid::regprocedure::text AS fn FROM pg_proc p"
        " JOIN pg_namespace n ON n.oid = p.pronamespace"
        " WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')"
        " AND n.nspname NOT LIKE 'pg\\_toast%'"
        " AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_proc'::regclass"
        "  AND d.objid = p.oid AND d.refclassid = 'pg_extension'::regclass AND d.deptype = 'e')"
        " AND EXISTS (SELECT 1 FROM aclexplode(coalesce(p.proacl, acldefault('f', p.proowner)))"
        "             a WHERE a.grantee = 0 AND a.privilege_type = 'EXECUTE')",
    )
    assert rows == []


async def test_no_view_reads_past_rls(seed: AsyncEngine) -> None:
    """A view runs as its owner, so only security_invoker views may exist."""
    rows = await catalog(
        seed,
        "SELECT n.nspname, c.relname FROM pg_class c"
        " JOIN pg_namespace n ON n.oid = c.relnamespace"
        " WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')"
        " AND n.nspname NOT LIKE 'pg\\_toast%'"
        " AND (c.relkind = 'm' OR (c.relkind = 'v'"
        " AND NOT coalesce('security_invoker=true' = ANY (c.reloptions), false)))",
    )
    assert rows == []


# ---------------------------------------------------------------- two tenants


@dataclass(frozen=True)
class Tenant:
    ws: uuid.UUID
    group: uuid.UUID
    owner: uuid.UUID
    ali: uuid.UUID
    sara: uuid.UUID
    dina: uuid.UUID  # a workspace member who is in no group
    session: uuid.UUID  # the owner's sign-in, with a used refresh token
    expense: uuid.UUID  # partly settled
    debt: uuid.UUID  # Ali owes the owner 100.00 of it and paid 40.00
    outstanding: Decimal
    settlement: uuid.UUID
    edited: uuid.UUID  # an expense at revision 2 with nothing settled
    edited_revision: uuid.UUID  # its current revision
    recurring: uuid.UUID  # the owner's monthly template (never due), linked to ``expense``

    @property
    def users(self) -> list[uuid.UUID]:
        return [self.owner, self.ali, self.sara, self.dina]

    def params(self, me: uuid.UUID | None = None) -> dict[str, Any]:
        return {"ws": self.ws, "users": self.users, "me": me}


@dataclass
class Scope:
    ws: uuid.UUID
    group: uuid.UUID


# 32 random bytes stand in for the sealed number and for the blind index.
PAYMENT_ACCOUNT = (
    "INSERT INTO qrza.payment_accounts (user_id, provider_id, account_type, account_title,"
    " account_number_ct, key_id, last4, number_blind_index) SELECT {user}, p.id,"
    " 'mobile_wallet', 'Seeded Wallet',"
    " decode(md5(random()::text) || md5(random()::text), 'hex'), 1, '1234',"
    " decode(md5(random()::text) || md5(random()::text), 'hex')"
    " FROM qrza.payment_providers p WHERE p.code = 'jazzcash'"
)

OWN_ROWS = (
    "INSERT INTO qrza.auth_identities (id, user_id, provider, provider_subject)"
    " VALUES (gen_random_uuid(), :me, 'google', gen_random_uuid()::text)",
    "INSERT INTO qrza.auth_sessions (id, user_id, family_id, refresh_token_hash, expires_at)"
    " VALUES (:sid, :me, :sid, :hash, now() + interval '1 day')",
    "INSERT INTO qrza.auth_refresh_tokens (token_hash, session_id, user_id, created_at)"
    " VALUES (:used, :sid, :me, now())",
    "INSERT INTO qrza.auth_tokens (id, user_id, purpose, token_hash, expires_at) VALUES"
    " (gen_random_uuid(), :me, 'email_verification', :hash, now() + interval '1 day')",
    "INSERT INTO qrza.notification_preferences (user_id, category, channel, enabled)"
    " VALUES (:me, 'expense_added', 'email', true)",
    "INSERT INTO qrza.push_devices (user_id, session_id, expo_push_token, platform, app_version)"
    " VALUES (:me, :sid, 'ExponentPushToken[' || md5(random()::text) || ']', 'ios', '1.0.0')",
    PAYMENT_ACCOUNT.format(user=":me"),
)
OWNER_ROWS = (
    "INSERT INTO qrza.categories (id, workspace_id, name, icon, color, created_by)"
    " VALUES (gen_random_uuid(), :ws, 'Chai', 'cup', '#123456', :me)",
    "INSERT INTO qrza.workspace_invitations (id, workspace_id, kind, email, token_hash, role,"
    " max_uses, expires_at, created_by) VALUES (gen_random_uuid(), :ws, 'email',"
    " 'guest-' || gen_random_uuid() || '@example.test', :hash, 'member', 1,"
    " now() + interval '7 days', :me)",
    # Offered, then cancelled, so a new offer is still possible.
    "INSERT INTO qrza.ownership_transfers (id, workspace_id, from_user_id, to_user_id,"
    " expires_at) VALUES (gen_random_uuid(), :ws, :me, :ali, now() + interval '7 days')",
    "UPDATE qrza.ownership_transfers SET status = 'cancelled' WHERE workspace_id = :ws",
    "INSERT INTO qrza.files (workspace_id, purpose, content_type, size_bytes)"
    " VALUES (:ws, 'expense_receipt', 'image/jpeg', 1024)",
    "INSERT INTO qrza.report_exports (workspace_id, scope, format, filters)"
    " VALUES (:ws, 'workspace', 'pdf', '{\"oversight\": false}')",
)


def even_split(owner: uuid.UUID, ali: uuid.UUID, sara: uuid.UUID, each: str) -> Draft:
    """The owner pays for three; Ali and Sara owe the owner a share each."""
    total = f"{3 * float(each):.2f}"
    return Draft(
        amount=total,
        payers={owner: total},
        shares={owner: each, ali: each, sara: each},
        debts=[(ali, owner, each), (sara, owner, each)],
    )


async def build_tenant(sessions: Sessions, seed: AsyncEngine) -> Tenant:
    """A workspace with a row in every table: members, a group, a custom category,
    invitations, a transfer, sign-ins, a partly settled expense and an edited one."""
    owner, ali, sara, dina = [await make_user(sessions) for _ in range(4)]
    ws = await make_workspace(sessions, owner)
    for who in (ali, sara, dina):
        await add_member(seed, ws, owner, who, "member")
    group = await make_group(sessions, ws, owner)
    for who in (ali, sara):
        await add_participant(sessions, owner, ws, group, who)
    team = Scope(ws, group)

    signed_in = {owner: uuid.uuid4(), ali: uuid.uuid4()}
    for me, sid in signed_in.items():
        async with tenant_session(sessions, TenantContext(user_id=me)) as s:
            for sql in OWN_ROWS:
                await exec_sql(s, sql, me=me, sid=sid, hash=token_bytes(32), used=token_bytes(32))
    async with tenant_session(sessions, TenantContext(user_id=owner, workspace_id=ws)) as s:
        for sql in OWNER_ROWS:
            await exec_sql(s, sql, ws=ws, me=owner, ali=ali, hash=token_bytes(32))
    async with tenant_session(sessions, TenantContext(user_id=owner, workspace_id=ws)) as s:
        await exec_sql(
            s,
            "INSERT INTO qrza.group_invitations (id, workspace_id, group_id, invitee_email,"
            " token_hash, expires_at, created_by) VALUES (gen_random_uuid(), :ws, :g,"
            " 'friend@example.test', :hash, now() + interval '7 days', :me)",
            ws=ws,
            g=group,
            me=owner,
            hash=token_bytes(32),
        )

    expense = await post_expense(sessions, team, owner, even_split(owner, ali, sara, "100.00"))
    [debt] = await run(
        sessions,
        "SELECT d.id, d.debtor_user_id, d.creditor_user_id FROM qrza.debts d"
        " WHERE d.expense_id = :e AND d.debtor_user_id = :ali",
        user=ali,
        workspace=ws,
        e=expense,
        ali=ali,
    )
    settlement = await settle(sessions, team, ali, debt, "40.00")
    async with tenant_session(sessions, TenantContext(user_id=owner, workspace_id=ws)) as s:
        for sql, purpose, parent in (
            (ATTACH_RECEIPT, "expense_receipt", expense),
            (ATTACH_PROOF, "settlement_proof", settlement.id),
        ):
            file_id = await ready_file(s, ws, purpose)
            await exec_sql(s, sql, ws=ws, f=file_id, p=parent)
        await exec_sql(s, COMMENT, ws=ws, p=expense, me=owner)
    edited = await post_expense(sessions, team, owner, even_split(owner, ali, sara, "30.00"))
    second = replace(even_split(owner, ali, sara, "20.00"), expense_id=edited)
    edited_revision = await revise(sessions, team, owner, second)
    # The app writes events only through app.notifications_caused (from a commit
    # hook these sessions do not have), so the seed role writes one per user here.
    async with seed.begin() as conn:
        for who in (owner, ali):
            await conn.execute(
                text(
                    "INSERT INTO qrza.outbox_events (user_id, workspace_id, event_type,"
                    " aggregate_id) VALUES (:u, :ws, 'notification.created', gen_random_uuid())"
                ),
                {"u": who, "ws": ws},
            )
    recurring = uuid.uuid4()
    async with tenant_session(sessions, TenantContext(user_id=owner, workspace_id=ws)) as s:
        await exec_sql(s, RECURRING.format(id=":id"), id=recurring, ws=ws, g=group, me=owner)
        await exec_sql(s, OCCURRENCE.format(day="'2026-12-01'"), ws=ws, rec=recurring, e=expense)
    return Tenant(
        ws=ws,
        group=group,
        owner=owner,
        ali=ali,
        sara=sara,
        dina=dina,
        session=signed_in[owner],
        expense=expense,
        debt=debt.id,
        outstanding=Decimal("60.00"),
        settlement=settlement.id,
        edited=edited,
        edited_revision=edited_revision,
        recurring=recurring,
    )


@pytest.fixture
async def world(app_sessions: Sessions, seed: AsyncEngine) -> dict[str, Tenant]:
    return {
        "a": await build_tenant(app_sessions, seed),
        "b": await build_tenant(app_sessions, seed),
    }


@pytest.fixture
def role_sessions(app_sessions: Sessions, readonly_sessions: Sessions) -> dict[str, Sessions]:
    return {"qrza_app": app_sessions, "qrza_readonly": readonly_sessions}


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


@pytest.mark.parametrize("role", APP_ROLES)
async def test_every_table_has_rows_for_each_tenant(
    role_sessions: dict[str, Sessions], seed: AsyncEngine, world: dict[str, Tenant], role: str
) -> None:
    """Guards the tests below against passing on empty tables."""
    tables = await tenant_tables(seed, role)
    assert set(await tenant_tables(seed)) - set(tables) <= {
        "auth_identities",
        "auth_sessions",
        "auth_refresh_tokens",
        "auth_tokens",
        "notifications",
        "notification_preferences",
        "push_devices",
        "files",
        "expense_attachments",
        "settlement_attachments",
        "expense_comments",
        "recurring_expenses",
        "recurring_occurrences",
        "report_exports",
        "audit_events",
        "payment_accounts",
        "outbox_events",
    }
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
            role_sessions[role], tables, t, TenantContext(t.owner, t.ws, oversight=True)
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


@pytest.mark.parametrize("role", APP_ROLES)
@pytest.mark.parametrize("scenario", SCENARIOS, ids=str)
async def test_no_tenant_rows_are_visible_across_tenants(
    role_sessions: dict[str, Sessions],
    seed: AsyncEngine,
    world: dict[str, Tenant],
    scenario: tuple[str | None, str | None],
    role: str,
) -> None:
    actor, workspace = scenario
    tables = await tenant_tables(seed, role)
    context = TenantContext(
        user_id=world[actor].owner if actor else None,
        workspace_id=world[workspace].ws if workspace else None,
        oversight=True,
    )
    for name, tenant in world.items():
        if (actor, workspace) == (name, name):
            continue  # their own workspace: test_every_table_has_rows_for_each_tenant
        seen = await count_rows(
            role_sessions[role], tables, tenant, context, exempt_own=actor == name
        )
        leaks = {table: n for table, n in seen.items() if n}
        assert leaks == {}, f"tenant {name}'s rows visible to {actor} in {workspace}"


async def private_user_columns(seed: AsyncEngine) -> list[str]:
    rows = await catalog(
        seed,
        "SELECT a.attname::text AS name FROM pg_attribute a WHERE a.attrelid = 'qrza.users'"
        "::regclass AND a.attnum > 0 AND NOT a.attisdropped ORDER BY a.attnum",
    )
    private = [r.name for r in rows if r.name not in PUBLIC_USER_COLUMNS]
    assert {"email", "phone_e164", "token_version", "last_active_workspace_id"} <= set(private)
    return private


@pytest.mark.parametrize("role", APP_ROLES)
async def test_a_member_of_both_workspaces_links_nothing_across_them(
    role_sessions: dict[str, Sessions], seed: AsyncEngine, world: dict[str, Tenant], role: str
) -> None:
    """X, one of A's members, joins B too. Nobody in B learns more about X than
    X's name, nor anything about A's other members, and X in B sees none of A."""
    a, b = world["a"], world["b"]
    sessions, x = role_sessions[role], a.ali
    await add_member(seed, b.ws, b.owner, x, "member")
    async with seed.begin() as conn:
        await conn.execute(
            text(
                "UPDATE qrza.users SET last_active_workspace_id = :ws, phone_e164 = :phone"
                " WHERE id = :x"
            ),
            {"ws": a.ws, "phone": f"+92300{randbelow(10**7):07d}", "x": x},
        )
    everyone = [*a.users, *b.users]

    async def visible(user: uuid.UUID, workspace: uuid.UUID | None) -> set[uuid.UUID]:
        rows = await run(
            sessions,
            "SELECT id, display_name FROM qrza.users WHERE id = ANY(:ids)",
            user=user,
            workspace=workspace,
            oversight=True,
            ids=everyone,
        )
        return {r.id for r in rows}

    # B's owner, in B: X's name, and nobody who is only in A.
    assert await visible(b.owner, b.ws) == {*b.users, x}
    for column in await private_user_columns(seed):
        with pytest.raises(DBAPIError) as caught:
            await run(
                sessions,
                f"SELECT {column} FROM qrza.users WHERE id = :x",  # noqa: S608
                user=b.owner,
                workspace=b.ws,
                x=x,
            )
        assert sqlstate(caught.value) == "42501", column
    # X sees each workspace's members only in that workspace, and only X elsewhere.
    assert await visible(x, b.ws) == {*b.users, x}
    assert await visible(x, a.ws) == set(a.users)
    assert await visible(x, None) == {x}
    # B's owner naming A's workspace sees only themselves.
    assert await visible(b.owner, a.ws) == {b.owner}
    # X's private columns are X's alone, through the profile function.
    if role == "qrza_app":
        profile = "SELECT id, last_active_workspace_id FROM app.current_user_profile()"
        assert await run(sessions, profile, user=x, workspace=b.ws) == [(x, a.ws)]
        assert await run(sessions, profile, user=b.owner, workspace=b.ws) == [(b.owner, None)]


@pytest.mark.parametrize("workspace", ["b", "a"])
async def test_other_tenant_cannot_update(
    app_sessions: Sessions, seed: AsyncEngine, world: dict[str, Tenant], workspace: str
) -> None:
    """B's owner touches each of A's rows with a no-op UPDATE: exactly 0 rows, or
    exactly 42501 where qrza_app holds no UPDATE privilege on the table at all."""
    tables = await tenant_tables(seed)
    shapes = {
        r.relname: r
        for r in await catalog(
            seed,
            "SELECT c.relname, has_any_column_privilege('qrza_app', c.oid, 'UPDATE') AS updatable,"
            " (SELECT a.attname FROM pg_attribute a WHERE a.attrelid = c.oid AND a.attnum > 0"
            "  AND NOT a.attisdropped"
            "  AND has_column_privilege('qrza_app', c.oid, a.attnum, 'SELECT')"
            "  AND has_column_privilege('qrza_app', c.oid, a.attnum, 'UPDATE')"
            "  ORDER BY a.attnum LIMIT 1) AS column,"
            " (SELECT a.attname FROM pg_attribute a WHERE a.attrelid = c.oid AND a.attnum = 1)"
            " AS first"
            " FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
            " WHERE n.nspname = 'qrza'",
        )
    }
    a, b = world["a"], world["b"]
    expected, outcomes = {}, {}
    for table, owned in tables.items():
        shape = shapes[table]
        if shape.updatable:
            assert shape.column, f"qrza_app may update {table} but no column it can also read"
            column, expected[table] = shape.column, "0 rows"
        else:
            column, expected[table] = shape.first, "42501"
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
            outcomes[table] = sqlstate(error) or str(error.orig)
    assert outcomes == expected


# ---------------------------------------------------------------- inserts


@dataclass(frozen=True)
class InsertCase:
    """One insert, written for a tenant T: T's owner acting in T's workspace, with
    the row in T's workspace and its parents (from parents(T)) in T.

    The control runs that shape for A and for B, and it must succeed (or, where
    control names one, fail with that SQLSTATE for everyone). Each variant then
    changes exactly one thing and names the one SQLSTATE that refuses it:
      actor     A's shape, but B's owner acts (in A's workspace, as :me)
      workspace B's shape, but the row names A's workspace
      parent    B's shape, but the parents are A's
    """

    sql: str
    refused: dict[str, str]
    parents: Callable[[Tenant], dict[str, Any]] = field(default=lambda t: {})
    # Made first in the same transaction, as the owner of the tenant it belongs to:
    # 'workspace', a new workspace nobody joined yet, for the row (as :ws);
    # 'revision', revision 3 of the parent's edited expense (as :r);
    # 'expense_receipt' or 'settlement_proof', a ready file of the parent's owner (as :f).
    fresh: str | None = None
    control: str | None = None


ATTACH_RECEIPT = (
    "INSERT INTO qrza.expense_attachments (file_id, workspace_id, expense_id) VALUES (:f, :ws, :p)"
)
ATTACH_PROOF = (
    "INSERT INTO qrza.settlement_attachments (file_id, workspace_id, settlement_id)"
    " VALUES (:f, :ws, :p)"
)
# The guard sets the author to the caller, whoever :me names.
COMMENT = (
    "INSERT INTO qrza.expense_comments (workspace_id, expense_id, author_id, body)"
    " VALUES (:ws, :p, :me, 'Paid in cash')"
)
NEXT_REVISION = (
    "INSERT INTO qrza.expense_revisions (id, workspace_id, expense_id, revision_no, kind,"
    " title, amount, currency, category_id, expense_date, split_method, created_by)"
    " VALUES ({id}, :ws, :e, 3, 'edit', 'Leak', 1, 'PKR', :cat, '2026-12-18', 'exact', :me)"
)
RECURRING = (
    "INSERT INTO qrza.recurring_expenses (id, workspace_id, group_id, created_by, template,"
    " rule, interval_count, start_date, next_occurrence) VALUES ({id}, :ws, :g, :me,"
    " '{{\"title\": \"Rent\"}}', 'monthly', 1, (now() AT TIME ZONE 'UTC')::date + 30,"
    " (now() AT TIME ZONE 'UTC')::date + 30)"
)
OCCURRENCE = (
    "INSERT INTO qrza.recurring_occurrences (workspace_id, recurring_expense_id,"
    " occurrence_date, expense_id) VALUES (:ws, :rec, {day}, :e)"
)
P0002, DENIED, CHECK = "P0002", "42501", "23514"

INSERTS = {
    "auth_identities": InsertCase(
        "INSERT INTO qrza.auth_identities (id, user_id, provider, provider_subject)"
        " VALUES (gen_random_uuid(), :uid, 'google', gen_random_uuid()::text)",
        {"actor": DENIED, "parent": DENIED},
        lambda t: {"uid": t.owner},
    ),
    "auth_sessions": InsertCase(
        "INSERT INTO qrza.auth_sessions (id, user_id, family_id, refresh_token_hash,"
        " expires_at) VALUES (gen_random_uuid(), :uid, gen_random_uuid(), :hash,"
        " now() + interval '1 day')",
        {"actor": DENIED, "parent": DENIED},
        lambda t: {"uid": t.owner},
    ),
    # The composite key also ties the row to a session of that same user.
    "auth_refresh_tokens": InsertCase(
        "INSERT INTO qrza.auth_refresh_tokens (token_hash, session_id, user_id, created_at)"
        " VALUES (:hash, :sid, :uid, now())",
        {"actor": DENIED, "parent": DENIED},
        lambda t: {"uid": t.owner, "sid": t.session},
    ),
    "auth_tokens": InsertCase(
        "INSERT INTO qrza.auth_tokens (id, user_id, purpose, token_hash, expires_at) VALUES"
        " (gen_random_uuid(), :uid, 'password_reset', :hash, now() + interval '1 day')",
        {"actor": DENIED, "parent": DENIED},
        lambda t: {"uid": t.owner},
    ),
    "workspaces": InsertCase(
        "INSERT INTO qrza.workspaces (id, type, name, owner_user_id, created_by)"
        " VALUES (gen_random_uuid(), 'organization', 'Leak', :uid, :uid)",
        {"actor": DENIED, "parent": DENIED},
        lambda t: {"uid": t.owner},
    ),
    "workspace_members": InsertCase(
        "INSERT INTO qrza.workspace_members (workspace_id, user_id, role, joined_via)"
        " VALUES (:ws, :me, 'owner', 'created')",
        {"actor": DENIED, "workspace": DENIED},
        fresh="workspace",
    ),
    "workspace_invitations": InsertCase(
        "INSERT INTO qrza.workspace_invitations (id, workspace_id, kind, email, token_hash,"
        " role, max_uses, expires_at, created_by) VALUES (gen_random_uuid(), :ws, 'email',"
        " 'leak@example.test', :hash, 'member', 1, now() + interval '7 days', :me)",
        {"actor": DENIED, "workspace": DENIED},
    ),
    "ownership_transfers": InsertCase(
        "INSERT INTO qrza.ownership_transfers (id, workspace_id, from_user_id, to_user_id,"
        " expires_at) VALUES (gen_random_uuid(), :ws, :me, :to, now() + interval '7 days')",
        {"actor": DENIED, "workspace": DENIED, "parent": DENIED},
        lambda t: {"to": t.ali},
    ),
    "groups": InsertCase(
        "INSERT INTO qrza.groups (id, workspace_id, name, created_by)"
        " VALUES (gen_random_uuid(), :ws, 'Leak', :me)",
        # guard_group_write: a workspace other than the current one is never writable.
        {"actor": DENIED, "workspace": CHECK},
    ),
    "categories": InsertCase(
        "INSERT INTO qrza.categories (id, workspace_id, name, icon, color, created_by)"
        " VALUES (gen_random_uuid(), :ws, 'Leak', 'leak', '#000000', :me)",
        {"actor": DENIED, "workspace": DENIED},
    ),
    "group_participants": InsertCase(
        "INSERT INTO qrza.group_participants (workspace_id, group_id, user_id,"
        " participant_type, added_by, joined_via) VALUES (:ws, :g, :who, 'member', :me, 'direct')",
        # parent: guard_participant_write finds no writable group of the current workspace.
        {"actor": DENIED, "workspace": DENIED, "parent": CHECK},
        lambda t: {"g": t.group, "who": t.dina},
    ),
    # guard_group_invitation_write: only a manager of a group of the current
    # workspace invites to it.
    "group_invitations": InsertCase(
        "INSERT INTO qrza.group_invitations (id, workspace_id, group_id, invitee_email,"
        " token_hash, expires_at, created_by) VALUES (gen_random_uuid(), :ws, :g,"
        " 'leak@example.test', :hash, now() + interval '7 days', :me)",
        {"actor": DENIED, "workspace": DENIED, "parent": DENIED},
        lambda t: {"g": t.group},
    ),
    "expenses": InsertCase(
        "INSERT INTO qrza.expenses (id, workspace_id, group_id, title, amount, currency,"
        " category_id, expense_date, split_method, created_by) VALUES (gen_random_uuid(),"
        " :ws, :g, 'Leak', 1, 'PKR', :cat, '2026-12-18', 'exact', :me)",
        # parent: with oversight B's owner may 'access' any group id, but a group
        # outside the current workspace is never writable.
        {"actor": P0002, "workspace": P0002, "parent": CHECK},
        lambda t: {"g": t.group, "cat": FOOD},
    ),
    "expense_revisions": InsertCase(
        NEXT_REVISION.format(id="gen_random_uuid()"),
        {"actor": P0002, "workspace": P0002, "parent": P0002},
        lambda t: {"e": t.edited, "cat": FOOD},
    ),
    "expense_payers": InsertCase(
        "INSERT INTO qrza.expense_payers (workspace_id, revision_id, user_id, amount)"
        " VALUES (:ws, :r, :who, 1)",
        {"actor": P0002, "workspace": P0002, "parent": P0002},
        lambda t: {"who": t.owner},
        fresh="revision",
    ),
    "expense_splits": InsertCase(
        "INSERT INTO qrza.expense_splits (workspace_id, revision_id, user_id, position,"
        " input_exact, share_amount) VALUES (:ws, :r, :who, 0, 1, 1)",
        {"actor": P0002, "workspace": P0002, "parent": P0002},
        lambda t: {"who": t.owner},
        fresh="revision",
    ),
    "expense_adjustments": InsertCase(
        "INSERT INTO qrza.expense_adjustments (id, workspace_id, expense_id, from_revision_id,"
        " to_revision_id, kind, created_by) VALUES (gen_random_uuid(), :ws, :e, :from, :r,"
        " 'edit', :me)",
        {"actor": P0002, "workspace": P0002, "parent": P0002},
        lambda t: {"e": t.edited, "from": t.edited_revision},
        fresh="revision",
    ),
    "debts": InsertCase(
        "INSERT INTO qrza.debts (id, workspace_id, group_id, expense_id, origin_revision_id,"
        " debtor_user_id, creditor_user_id, currency, original_amount, current_amount,"
        " outstanding_amount) VALUES (gen_random_uuid(), :ws, :g, :e, :r, :debtor, :creditor,"
        " 'PKR', 1, 0, 0)",
        {"actor": P0002, "workspace": P0002, "parent": P0002},
        lambda t: {"g": t.group, "e": t.edited, "debtor": t.ali, "creditor": t.owner},
        fresh="revision",
    ),
    "settlements": InsertCase(
        "INSERT INTO qrza.settlements (id, workspace_id, group_id, debt_id, payer_user_id,"
        " recipient_user_id, recorded_by, amount, currency, method, policy_applied, status,"
        " idempotency_key) VALUES (gen_random_uuid(), :ws, :g, :d, :debtor, :creditor, :me, 1,"
        " 'PKR', 'cash', 'automatic', 'completed', gen_random_uuid()::text)",
        {"actor": P0002, "workspace": P0002, "parent": P0002},
        lambda t: {"g": t.group, "d": t.debt, "debtor": t.ali, "creditor": t.owner},
    ),
    "debt_ledger_entries": InsertCase(
        "INSERT INTO qrza.debt_ledger_entries (workspace_id, debt_id, entry_type, amount,"
        " outstanding_after, actor_user_id) VALUES (:ws, :d, 'write_off', :amount, 0, :me)",
        {"actor": P0002, "workspace": P0002, "parent": P0002},
        lambda t: {"d": t.debt, "amount": -t.outstanding},
    ),
    # Only the settlements trigger writes history (its policy needs
    # pg_trigger_depth() > 0), so a direct insert is refused even for A's owner;
    # the settlements case covers the path that writes it.
    "settlement_status_history": InsertCase(
        "INSERT INTO qrza.settlement_status_history (workspace_id, settlement_id, to_status,"
        " actor_user_id) VALUES (:ws, :s, 'completed', :me)",
        {"actor": DENIED, "workspace": DENIED, "parent": DENIED},
        lambda t: {"s": t.settlement},
        control=DENIED,
    ),
    # Only the notify_* triggers write notifications (the insert policy needs
    # pg_trigger_depth() > 0), so a direct insert is refused even for A's owner; the
    # expenses, settlements and ownership_transfers cases cover the paths that write them.
    "notifications": InsertCase(
        "INSERT INTO qrza.notifications (user_id, workspace_id, category, title, body)"
        " VALUES (:uid, :ws, 'security', 'Forged', 'Forged')",
        {"actor": DENIED, "workspace": DENIED, "parent": DENIED},
        lambda t: {"uid": t.ali},
        control=DENIED,
    ),
    # Only the database writes events, for notifications the caller just caused
    # (app.notifications_caused); never by hand, for anyone.
    "outbox_events": InsertCase(
        "INSERT INTO qrza.outbox_events (user_id, workspace_id, event_type, aggregate_id)"
        " VALUES (:uid, :ws, 'notification.created', gen_random_uuid())",
        {"actor": DENIED, "workspace": DENIED, "parent": DENIED},
        lambda t: {"uid": t.owner},
        control=DENIED,
    ),
    "notification_preferences": InsertCase(
        "INSERT INTO qrza.notification_preferences (user_id, category, channel, enabled)"
        " VALUES (:uid, 'invitation', 'push', false)",
        {"actor": DENIED, "parent": DENIED},
        lambda t: {"uid": t.owner},
    ),
    # Only for oneself (the provider is platform data, not a tenant's).
    "payment_accounts": InsertCase(
        PAYMENT_ACCOUNT.format(user=":uid"),
        {"actor": DENIED, "parent": DENIED},
        lambda t: {"uid": t.owner},
    ),
    "push_devices": InsertCase(
        "INSERT INTO qrza.push_devices (user_id, session_id, expo_push_token, platform,"
        " app_version) VALUES (:uid, :sid, 'ExpoPushToken[' || md5(random()::text) || ']',"
        " 'android', '2.0')",
        {"actor": DENIED, "parent": DENIED},
        lambda t: {"uid": t.owner, "sid": t.session},
    ),
    # The guard sets the uploader to the caller; only Owners, Admins and Members of
    # the current workspace upload, into it.
    "files": InsertCase(
        "INSERT INTO qrza.files (workspace_id, purpose, content_type, size_bytes)"
        " VALUES (:ws, 'settlement_proof', 'image/png', 2048)",
        {"actor": DENIED, "workspace": DENIED},
    ),
    # The guards find neither another tenant's record nor its files, and check that
    # the row's workspace is the record's.
    "expense_attachments": InsertCase(
        ATTACH_RECEIPT,
        {"actor": P0002, "workspace": P0002, "parent": P0002},
        lambda t: {"p": t.expense},
        fresh="expense_receipt",
    ),
    "settlement_attachments": InsertCase(
        ATTACH_PROOF,
        {"actor": P0002, "workspace": P0002, "parent": P0002},
        lambda t: {"p": t.settlement},
        fresh="settlement_proof",
    ),
    # The guard sets the creator to the caller, whoever :me names, and admits only
    # someone who may record expenses in a group of the current workspace.
    "recurring_expenses": InsertCase(
        RECURRING.format(id="gen_random_uuid()"),
        {"actor": DENIED, "workspace": P0002, "parent": DENIED},
        lambda t: {"g": t.group},
    ),
    # Only the template's creator links, an expense they made in its group.
    "recurring_occurrences": InsertCase(
        OCCURRENCE.format(day="'2027-01-01'"),
        {"actor": DENIED, "workspace": DENIED, "parent": DENIED},
        lambda t: {"rec": t.recurring, "e": t.edited},
    ),
    # The guard finds no other tenant's expense; the row's workspace must be the
    # expense's.
    "expense_comments": InsertCase(
        COMMENT,
        {"actor": P0002, "workspace": P0002, "parent": P0002},
        lambda t: {"p": t.expense},
    ),
    # The guard sets the requester to the caller; only active members of the
    # current workspace ask for exports, in it.
    "report_exports": InsertCase(
        "INSERT INTO qrza.report_exports (workspace_id, scope, format, filters)"
        " VALUES (:ws, 'personal', 'csv', '{}')",
        {"actor": DENIED, "workspace": DENIED},
    ),
    # Everything but an Owner's or Admin's own oversight read comes from the audit
    # triggers; that read only in the current workspace, by its Owner or an Admin.
    "audit_events": InsertCase(
        "INSERT INTO qrza.audit_events (workspace_id, actor_user_id, actor_type, action,"
        " entity_type, entity_id, summary) VALUES (:ws, :me, 'user', 'oversight.read',"
        " 'workspace', :ws, 'Read with oversight')",
        {"actor": DENIED, "workspace": DENIED},
    ),
}
NOT_INSERTED = {
    "users": "A row has no tenant; you insert only your own (test_identity_tenancy_rls).",
}

VARIANTS = {  # (actor, context, row, parent)
    "control_a": ("a", "a", "a", "a"),
    "control_b": ("b", "b", "b", "b"),
    "actor": ("b", "a", "a", "a"),
    "workspace": ("b", "b", "a", "b"),
    "parent": ("b", "b", "b", "a"),
}
INSERT_CASES = [
    pytest.param(table, variant, id=f"{table}-{variant}")
    for table, case in INSERTS.items()
    for variant in ("control_a", "control_b", *case.refused)
]


async def test_every_table_has_an_insert_case(seed: AsyncEngine) -> None:
    assert set(INSERTS) | set(NOT_INSERTED) == set(await tenant_tables(seed))


async def fresh_workspace(s: AsyncSession, t: Tenant) -> uuid.UUID:
    ws = uuid.uuid4()
    await apply_tenant_context(s, TenantContext(user_id=t.owner))
    await exec_sql(
        s,
        "INSERT INTO qrza.workspaces (id, type, name, owner_user_id, created_by)"
        " VALUES (:id, 'organization', 'Fresh', :me, :me)",
        id=ws,
        me=t.owner,
    )
    return ws


async def fresh_revision(s: AsyncSession, t: Tenant) -> uuid.UUID:
    revision = uuid.uuid4()
    await apply_tenant_context(s, TenantContext(user_id=t.owner, workspace_id=t.ws))
    await exec_sql(
        s, NEXT_REVISION.format(id=":id"), id=revision, ws=t.ws, e=t.edited, cat=FOOD, me=t.owner
    )
    return revision


async def attempt(
    sessions: Sessions,
    case: InsertCase,
    *,
    actor: Tenant,
    context: Tenant,
    row: Tenant,
    parent: Tenant,
) -> str | None:
    """Run case in one transaction that is always rolled back; the SQLSTATE that
    refused the insert, or None if it went in."""
    params = {"ws": row.ws, "me": actor.owner, "hash": token_bytes(32), **case.parents(parent)}
    async with sessions() as s:
        await s.begin()
        try:
            if case.fresh == "workspace":
                params["ws"] = await fresh_workspace(s, row)
            elif case.fresh == "revision":
                params["r"] = await fresh_revision(s, parent)
            elif case.fresh is not None:
                await apply_tenant_context(
                    s, TenantContext(user_id=parent.owner, workspace_id=parent.ws)
                )
                params["f"] = await ready_file(s, parent.ws, case.fresh)
            await apply_tenant_context(
                s, TenantContext(user_id=actor.owner, workspace_id=context.ws, oversight=True)
            )
            try:
                await s.execute(text(case.sql), params)
            except DBAPIError as error:
                return sqlstate(error) or str(error.orig)
            return None
        finally:
            await s.rollback()


@pytest.mark.parametrize(("table", "variant"), INSERT_CASES)
async def test_inserts_need_the_tenants_own_shape(
    app_sessions: Sessions, world: dict[str, Tenant], table: str, variant: str
) -> None:
    case = INSERTS[table]
    actor, context, row, parent = (world[name] for name in VARIANTS[variant])
    outcome = await attempt(
        app_sessions, case, actor=actor, context=context, row=row, parent=parent
    )
    if variant.startswith("control"):
        assert outcome == case.control, f"the valid shape is refused: {outcome}"
    else:
        assert outcome == case.refused[variant]
