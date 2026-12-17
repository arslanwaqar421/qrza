import subprocess
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]


def _alembic(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        check=False,
    )


def test_single_migration_head() -> None:
    result = _alembic("heads")
    assert result.returncode == 0, result.stderr
    assert len(result.stdout.strip().splitlines()) == 1


@pytest.mark.integration
def test_upgrade_and_downgrade_round_trip() -> None:
    for args in (("upgrade", "head"), ("downgrade", "base"), ("upgrade", "head")):
        result = _alembic(*args)
        assert result.returncode == 0, result.stderr
