"""The load-test seed writes thousands of rows, so it only runs against a throwaway database."""

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

_SEED = Path(__file__).parents[2] / "loadtest" / "seed.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("loadtest_seed", _SEED)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


seed = _load()

GOOD = "postgresql+asyncpg://qrza_app:x@pgbouncer:6432/qrza_loadtest"


@pytest.mark.parametrize("environment", ["local", "test"])
def test_accepts_a_loadtest_database(environment: str) -> None:
    seed.check_target(environment, GOOD, GOOD)


@pytest.mark.parametrize("environment", ["production", "staging", "", None])
def test_refuses_another_environment(environment: str | None) -> None:
    with pytest.raises(seed.UnsafeTargetError, match="QRZA_ENVIRONMENT"):
        seed.check_target(environment, GOOD)


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+asyncpg://qrza_app:x@pgbouncer:6432/qrza",
        "postgresql+asyncpg://qrza_app:x@pgbouncer:6432/qrza_loadtest_old",
        "postgresql+asyncpg://qrza_app:x@pgbouncer:6432",
        None,
    ],
)
def test_refuses_a_database_without_the_suffix(url: str | None) -> None:
    with pytest.raises(seed.UnsafeTargetError, match="_loadtest"):
        seed.check_target("local", url)


def test_refuses_when_any_one_database_is_wrong() -> None:
    admin = "postgresql+asyncpg://qrza:x@postgres:5432/qrza"
    with pytest.raises(seed.UnsafeTargetError):
        seed.check_target("local", GOOD, admin)
