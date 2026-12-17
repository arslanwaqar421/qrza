"""Initial empty baseline.

Revision ID: 0001
Revises:
Create Date: 2026-12-17

The first schema revision (roles, extensions and tenancy tables from the
Database Design Document) builds on top of this one.
"""

from collections.abc import Sequence

revision: str = "0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
