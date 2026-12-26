"""The caller's home and activity across every workspace they belong to, or are a
guest in.

Row-level security shows one workspace at a time, so each is read in its own
transaction, as the caller, exactly as its own screens would be: nothing here
sees more than those do, and oversight is never on. The work grows with the
number of workspaces one person is in, which is small.
"""

import uuid
from collections import defaultdict
from collections.abc import AsyncIterator
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.paging import CURSOR_PAGE_MAX
from qrza.modules.audit.public import activity_across
from qrza.modules.groups.public import open_participant_scope, shared_groups_of
from qrza.modules.reporting.domain.home import (
    CurrencyTotal,
    Home,
    HomeGroup,
    PlacedEvent,
    WaitingPayment,
)
from qrza.modules.reporting.domain.reports import to_units
from qrza.modules.reporting.repo import home as repo
from qrza.modules.reporting.repo.reports import my_outstanding
from qrza.modules.tenancy.public import WorkspaceScope, list_workspaces

Sessions = async_sessionmaker[AsyncSession]


@dataclass(frozen=True, slots=True)
class _Place:
    """A workspace the caller has groups in. ``shared_by`` holds who shared each
    group with a guest, and is empty for a member."""

    workspace_id: uuid.UUID
    name: str
    status: str
    currency: str
    shared_by: dict[uuid.UUID, str]


async def _places(sessions: Sessions, user_id: uuid.UUID) -> list[_Place]:
    places: dict[uuid.UUID, _Place] = {}
    cursor: str | None = None
    while True:
        found, cursor = await list_workspaces(sessions, user_id, CURSOR_PAGE_MAX, cursor)
        for w in found:
            places[w.id] = _Place(w.id, w.name, w.status, w.base_currency, {})
        if cursor is None:
            break
    for g in await shared_groups_of(sessions, user_id):
        place = places.setdefault(
            g.workspace_id,
            _Place(g.workspace_id, g.workspace_name, g.workspace_status, g.currency, {}),
        )
        place.shared_by[g.group_id] = g.shared_by
    return list(places.values())


async def _scopes(
    sessions: Sessions, user_id: uuid.UUID, places: list[_Place]
) -> AsyncIterator[tuple[_Place, WorkspaceScope]]:
    """Each place with the caller's transaction there, one open at a time. One they
    left in the meantime is skipped."""
    for place in places:
        async with open_participant_scope(sessions, user_id, place.workspace_id) as scope:
            if scope is not None:
                yield place, scope


async def home(sessions: Sessions, user_id: uuid.UUID) -> Home:
    """Totals per currency (never added together across currencies), the payments
    waiting for the caller, and their groups, the last used first."""
    owed: defaultdict[str, int] = defaultdict(int)
    owes: defaultdict[str, int] = defaultdict(int)
    used: defaultdict[str, int] = defaultdict(int)
    groups: list[HomeGroup] = []
    waiting: list[WaitingPayment] = []
    async for place, scope in _scopes(sessions, user_id, await _places(sessions, user_id)):
        currency = place.currency
        rows = await repo.my_groups(scope.session)
        if not rows:
            continue
        used[currency] += len(rows)
        owed_to_me, i_owe = await my_outstanding(scope.session)
        owed[currency] += to_units(owed_to_me, currency)
        owes[currency] += to_units(i_owe, currency)
        groups += [
            HomeGroup(
                workspace_id=place.workspace_id,
                workspace_name=place.name,
                workspace_status=place.status,
                role=scope.role,
                shared_by=place.shared_by.get(r.group_id),
                group_id=r.group_id,
                group_name=r.group_name,
                group_status=r.group_status,
                image_id=r.image_id,
                currency=currency,
                net=to_units(r.net, currency),
                last_activity_at=r.last_activity_at,
            )
            for r in rows
        ]
        # Nothing can be answered in an archived workspace, or by a Viewer.
        if place.status == "active" and scope.role != "viewer":
            waiting += [
                WaitingPayment(
                    settlement_id=w.settlement_id,
                    workspace_id=place.workspace_id,
                    group_id=w.group_id,
                    group_name=w.group_name,
                    payer_id=w.payer_id,
                    payer_name=w.payer_name,
                    payer_avatar_id=w.payer_avatar_id,
                    amount=to_units(w.amount, w.currency),
                    currency=w.currency,
                    created_at=w.created_at,
                )
                for w in await repo.waiting_for_me(scope.session)
            ]
    groups.sort(key=lambda g: (g.last_activity_at, g.group_id), reverse=True)
    waiting.sort(key=lambda w: (w.created_at, w.settlement_id), reverse=True)
    # The currency of most of their groups leads.
    currencies = sorted(used, key=lambda c: (-used[c], c))
    return Home(
        totals=[CurrencyTotal(c, owed[c], owes[c]) for c in currencies],
        waiting=waiting[: repo.WAITING_MAX],
        groups=groups,
    )


async def activity(
    sessions: Sessions, user_id: uuid.UUID, limit: int, cursor: str | None = None
) -> tuple[list[PlacedEvent], str | None]:
    """A page of what happened in all of the caller's groups, newest first, and the
    next page's cursor. A cursor this list did not give out is a 400."""
    where: dict[uuid.UUID, tuple[uuid.UUID, str]] = {}

    async def scopes() -> AsyncIterator[WorkspaceScope]:
        async for place, scope in _scopes(sessions, user_id, await _places(sessions, user_id)):
            for group_id, name in (await repo.group_names(scope.session)).items():
                where[group_id] = (place.workspace_id, name)
            yield scope

    events, following = await activity_across(scopes(), limit, cursor)
    placed = [PlacedEvent(e, *where[e.group_id]) for e in events if e.group_id in where]
    return placed, following
