"""The nightly reconciliation finds a debt out of step with its ledger (migration 0050)."""

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from qrza.core.db import TenantContext, tenant_session
from qrza.core.reconciliation import SAMPLE, find_mismatches, report

from .helpers import Sessions
from .test_ledger_posting import Team, debts_of, dinner, post, team

__all__ = ["team"]  # fixture used by name

pytestmark = pytest.mark.integration


async def tamper(seed: AsyncEngine, debt_id: object, by: str) -> None:
    """Change a stored outstanding amount behind the ledger's back, as a superuser
    with the triggers off: what reconciliation exists to catch."""
    async with seed.begin() as conn:
        await conn.execute(text("SET LOCAL session_replication_role = replica"))
        await conn.execute(
            text(
                f"UPDATE qrza.debts SET outstanding_amount = outstanding_amount {by} 1"  # noqa: S608
                " WHERE id = :d"
            ),
            {"d": debt_id},
        )


async def test_a_debt_out_of_step_with_its_ledger_is_reported(
    app_sessions: Sessions, seed: AsyncEngine, team: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    expense = await post(app_sessions, team, team.ali, dinner(team))
    [debt] = await debts_of(app_sessions, team, expense)
    assert all(debt.id not in m.sample for m in await find_mismatches(app_sessions))

    await tamper(seed, debt.id, "-")
    try:
        found = {m.kind: m for m in await find_mismatches(app_sessions)}
        assert found["debt_outstanding"].count >= 1
        assert len(found["debt_outstanding"].sample) <= SAMPLE
        alerts: list[str] = []
        monkeypatch.setattr("qrza.core.reconciliation.alert", lambda m, **_: alerts.append(m))
        report(list(found.values()))
        assert any("debt_outstanding" in a for a in alerts)
        # Only the system may ask: with a user in context the answer is empty.
        context = TenantContext(user_id=team.ali, workspace_id=team.ws)
        async with tenant_session(app_sessions, context) as session:
            rows = await session.execute(text("SELECT * FROM app.ledger_mismatches(5)"))
            assert rows.all() == []
    finally:
        await tamper(seed, debt.id, "+")
    after = await find_mismatches(app_sessions)
    assert all(debt.id not in m.sample for m in after)
