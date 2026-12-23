"""Nightly ledger reconciliation (SAD 10.1; migration 0050).

Beat runs ``qrza.reconcile_ledger`` once a night on the ``scheduled`` queue. It
asks ``app.ledger_mismatches`` (read-only, SECURITY DEFINER, system context only)
to recompute every debt's outstanding amount from its ledger entries and every
revision's payer and split totals, across all workspaces. The answer is counts
and a sample of ids per kind; no amounts or names. Any mismatch is logged as an
error and sent to GlitchTip as an alert, which is what pages someone.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.db import TenantContext, tenant_session
from qrza.core.logging import get_logger
from qrza.core.telemetry import alert

RECONCILE_TASK = "qrza.reconcile_ledger"
RECONCILE_QUEUE = "scheduled"
# When Beat runs it, in UTC: after the nightly backup (docs/runbooks/backups.md).
RECONCILE_HOUR = 3
RECONCILE_MINUTE = 15
SAMPLE = 20

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class Mismatch:
    kind: str
    count: int
    sample: list[uuid.UUID]


async def find_mismatches(sessions: async_sessionmaker[AsyncSession]) -> list[Mismatch]:
    """Every kind of check that found rows out of step, as the system."""
    async with tenant_session(sessions, TenantContext()) as session:
        rows = await session.execute(
            text("SELECT kind, mismatches, sample FROM app.ledger_mismatches(:n)"), {"n": SAMPLE}
        )
        return [Mismatch(r.kind, int(r.mismatches), list(r.sample)) for r in rows]


def report(mismatches: list[Mismatch]) -> None:
    """Log the result; alert on any mismatch."""
    if not mismatches:
        log.info("ledger_reconciled", mismatches=0)
        return
    for m in mismatches:
        log.error("ledger_mismatch", kind=m.kind, count=m.count, sample=[str(i) for i in m.sample])
        alert(f"ledger reconciliation: {m.count} {m.kind} mismatch(es)", kind=m.kind)
