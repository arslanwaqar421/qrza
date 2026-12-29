"""Tell a device its owner removed apart from one that signed out.

Revision ID: 0067
Revises: 0066
Create Date: 2026-12-30

Signing out another device (``DELETE /auth/sessions/{id}``) now stores
``revoked_reason`` ``device_removed`` instead of ``logout``, so that device signing
in again is reported like a new one.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0067"
down_revision: str | Sequence[str] | None = "0066"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CONSTRAINT = "auth_sessions_revoked_reason_check"
OLD_REASONS = "'logout', 'logout_all', 'password_change', 'reuse_detected', 'admin', 'deactivated'"


def _check(reasons: str) -> None:
    op.execute(f"ALTER TABLE qrza.auth_sessions DROP CONSTRAINT {CONSTRAINT}")
    op.execute(
        f"ALTER TABLE qrza.auth_sessions ADD CONSTRAINT {CONSTRAINT}"
        f" CHECK (revoked_reason IN ({reasons}))"
    )


def upgrade() -> None:
    _check(f"{OLD_REASONS}, 'device_removed'")


def downgrade() -> None:
    # The owner is subject to forced RLS too: lift it to rewrite every user's rows.
    op.execute("ALTER TABLE qrza.auth_sessions NO FORCE ROW LEVEL SECURITY")
    op.execute(
        "UPDATE qrza.auth_sessions SET revoked_reason = 'logout'"
        " WHERE revoked_reason = 'device_removed'"
    )
    op.execute("ALTER TABLE qrza.auth_sessions FORCE ROW LEVEL SECURITY")
    _check(OLD_REASONS)
