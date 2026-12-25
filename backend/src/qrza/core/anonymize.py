"""Anonymising deleted accounts (migration 0056).

``anonymize_accounts`` runs in the worker, hourly by Beat on the ``scheduled``
queue. It asks which accounts had their deletion requested at least 30 days ago (ids
only), then has the database erase each one's personal data in a transaction of its
own; the ledger keeps its rows and shows "Deleted user".

``app.anonymize_account`` checks everything again with the user's row locked, so a
second run, two at once or a cancellation at the same moment is safe. An account with
an open balance is held back and tried again on every pass. One that fails is logged
and left for the next pass. Logs carry ids and counts only.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.db import TenantContext, sqlstate, tenant_session
from qrza.core.logging import get_logger

ANONYMIZE_TASK = "qrza.anonymize_accounts"
ANONYMIZE_QUEUE = "scheduled"
ANONYMIZE_EVERY_SECONDS = 3600
# Per pass; the rest wait for the next one.
ANONYMIZE_BATCH = 200

log = get_logger(__name__)

Sessions = async_sessionmaker[AsyncSession]


@dataclass(frozen=True, slots=True)
class Anonymized:
    """What one pass did."""

    erased: int = 0
    held: int = 0
    failed: int = 0


async def _due(sessions: Sessions) -> list[uuid.UUID]:
    async with tenant_session(sessions, TenantContext()) as session:
        rows = await session.scalars(
            text("SELECT app.accounts_due_for_deletion(:n)"), {"n": ANONYMIZE_BATCH}
        )
        return list(rows)


async def _anonymize(sessions: Sessions, user_id: uuid.UUID) -> str:
    async with tenant_session(sessions, TenantContext()) as session:
        outcome = await session.scalar(
            text("SELECT app.anonymize_account(:user)"), {"user": user_id}
        )
    return str(outcome)


async def anonymize_accounts(sessions: Sessions) -> Anonymized:
    erased = held = failed = 0
    for user_id in await _due(sessions):
        try:
            outcome = await _anonymize(sessions, user_id)
        except DBAPIError as error:
            log.error("anonymize_failed", user_id=str(user_id), state=sqlstate(error))
            failed += 1
            continue
        if outcome == "erased":
            log.info("account_anonymized", user_id=str(user_id))
            erased += 1
        elif outcome == "held":
            log.warning("anonymize_held_back", user_id=str(user_id))
            held += 1
    return Anonymized(erased=erased, held=held, failed=failed)
