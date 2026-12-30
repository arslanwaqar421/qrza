"""The record of a refused action (SAD 5.3), sampled so a loop cannot flood the log.

It is written in a transaction of its own: the refused request's was rolled
back. It names who was refused and on which route, never what they asked for:
Owners and Admins read it, and an id could reveal a group they cannot open.
"""

import uuid

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.db import TenantContext, tenant_session
from qrza.core.rate_limit import RateRule, within_limits
from qrza.modules.audit.domain.model import ACCESS_DENIED, DeniedKind
from qrza.modules.audit.repo import events as repo

HOUR = 3600
SAME_REFUSAL_PER_HOUR = 1
REFUSALS_PER_HOUR = 20

_REFUSED: dict[DeniedKind, str] = {
    "role": "an action their role does not allow",
    "oversight": "access with oversight",
    "payment_account": "access to someone's payment account",
}


async def record_access_denied(
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    *,
    user_id: uuid.UUID,
    workspace_id: uuid.UUID,
    kind: DeniedKind,
    method: str,
    route: str,
    code: str,
) -> None:
    """One event, unless the same refusal or too many of the caller's were already
    recorded this hour."""
    # Two calls, so that a repeat dropped by the first does not count in the second.
    same = f"{user_id}:{workspace_id}:{method}:{route}:{code}"
    for rule in (
        RateRule("access_denied:same", same, SAME_REFUSAL_PER_HOUR, HOUR),
        RateRule("access_denied:user", f"{user_id}:{workspace_id}", REFUSALS_PER_HOUR, HOUR),
    ):
        if not await within_limits(redis, [rule]):
            return
    async with tenant_session(sessions, TenantContext(user_id, workspace_id)) as session:
        name = await repo.actor_name(session, user_id) or "Someone"
        await repo.insert_event(
            session,
            action=ACCESS_DENIED,
            workspace_id=workspace_id,
            actor_id=user_id,
            group_id=None,
            entity_type="workspace",
            entity_id=workspace_id,
            summary=f"{name} was refused {_REFUSED[kind]}",
            after={"kind": kind, "method": method, "route": route, "code": code},
        )
