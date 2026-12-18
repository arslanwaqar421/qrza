import pytest

from tests.conftest import run_alembic


def test_single_migration_head() -> None:
    result = run_alembic("heads")
    assert result.returncode == 0, result.stderr
    assert len(result.stdout.strip().splitlines()) == 1


@pytest.mark.integration
def test_upgrade_and_downgrade_round_trip(migrated_database: None) -> None:
    for args in (("downgrade", "base"), ("upgrade", "head")):
        result = run_alembic(*args)
        assert result.returncode == 0, result.stderr
