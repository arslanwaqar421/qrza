"""The notification categories the database accepts are the ones the code knows
(as the latest migration that changes them lists them)."""

import importlib.util
import re
from pathlib import Path

from qrza.modules.notifications.domain.model import CATEGORIES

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
