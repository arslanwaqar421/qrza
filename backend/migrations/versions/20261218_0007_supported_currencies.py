"""Limit a workspace's base currency to the currencies the ledger supports.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-18

Until now base_currency took any three capital letters, but the money domain
(qrza.core.money) only parses and stores some currencies. A workspace in any
other currency could never record an expense.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007"
down_revision: str | Sequence[str] | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# A literal copy of qrza.core.money.SUPPORTED_CURRENCIES as of this revision.
# Migrations must not change when the application code does, so this is not
# imported; tests/unit/test_money.py checks that the two lists still match.
SUPPORTED_CURRENCIES = ("PKR", "USD", "EUR", "GBP", "AED", "SAR", "QAR", "CAD", "AUD", "INR", "JPY")

CONSTRAINT = "workspaces_base_currency_supported"


def upgrade() -> None:
    codes = ", ".join(f"'{code}'" for code in SUPPORTED_CURRENCIES)
    op.execute(
        f"ALTER TABLE qrza.workspaces ADD CONSTRAINT {CONSTRAINT}"
        f" CHECK (base_currency IN ({codes}))"
    )


def downgrade() -> None:
    op.execute(f"ALTER TABLE qrza.workspaces DROP CONSTRAINT {CONSTRAINT}")
