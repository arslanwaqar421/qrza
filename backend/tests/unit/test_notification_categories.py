"""The notification categories the database accepts are the ones the code knows
(as the latest migration that changes them lists them), and what a push of each
says."""

import importlib.util
import re
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest

from qrza.modules.notifications.domain.model import CATEGORIES
from qrza.modules.notifications.repo.notifications import NotificationRow
from qrza.modules.notifications.service.delivery import PUSH_BODIES, PUSH_TITLE, _push

MIGRATION = (
    Path(__file__).resolve().parents[2] / "migrations/versions/20261218_0021_expense_comments.py"
)


def test_the_migration_and_the_model_list_the_same_categories() -> None:
    spec = importlib.util.spec_from_file_location("expense_comments_0021", MIGRATION)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    in_database = re.findall(r"'([a-z_]+)'", migration.CATEGORIES)
    assert in_database == list(CATEGORIES)


def test_every_category_has_its_own_fixed_push_text() -> None:
    assert set(PUSH_BODIES) == set(CATEGORIES)


@pytest.mark.parametrize("category", CATEGORIES)
def test_a_push_carries_fixed_text_and_ids_only(category: str) -> None:
    """Whatever the notification says, a push shows nothing personal on a lock
    screen and its data holds only ids the app reads after sign-in."""
    row = NotificationRow(
        id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        category=category,
        title="Sara paid 1500.00 for Dinner",
        body="Sara (sara@example.com) paid 1500.00",
        entity_type="expense",
        entity_id=uuid.uuid4(),
        data={"amount": "1500.00", "name": "Sara"},
        read_at=None,
        created_at=datetime.now(UTC),
    )
    message = _push(row, "ExponentPushToken[abc]")
    assert (message.title, message.body) == (PUSH_TITLE, PUSH_BODIES[category])
    assert message.data == {
        "notification_id": str(row.id),
        "category": category,
        "workspace_id": str(row.workspace_id),
        "entity_type": "expense",
        "entity_id": str(row.entity_id),
    }
    shown = repr((message.title, message.body, message.data))
    for personal in ("Sara", "1500", "Dinner", "example.com"):
        assert personal not in shown
