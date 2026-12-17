"""Argon2id password hashing, normalisation and the hashing slots."""

import asyncio
import time

import pytest
from argon2 import PasswordHasher, Type

from qrza.modules.auth.domain.errors import PasswordHashingBusyError
from qrza.modules.auth.service import passwords
from qrza.modules.auth.service.passwords import PasswordWork


@pytest.fixture
def work() -> PasswordWork:
    return PasswordWork(slots=4, wait_seconds=5)


async def test_hash_uses_the_decided_parameters(work: PasswordWork) -> None:
    hashed = await work.hash("correct horse battery")
    assert hashed.startswith("$argon2id$v=19$m=65536,t=3,p=2$")
    assert "correct horse" not in hashed


async def test_verify_accepts_only_the_right_password(work: PasswordWork) -> None:
    hashed = await work.hash("correct horse battery")
    assert await work.verify(hashed, "correct horse battery")
    assert not await work.verify(hashed, "correct horse batterY")
    assert not await work.verify("not-a-hash", "correct horse battery")


async def test_missing_hash_never_verifies(work: PasswordWork) -> None:
    assert not await work.verify(None, "qrza-timing-equaliser")
    assert not await work.verify(None, "anything at all")


@pytest.mark.parametrize(
    ("typed", "stored"),
    [
        ("cafe\u0301 au lait!", "caf\u00e9 au lait!"),  # decomposed vs composed accent
        (
            "\uff50\uff41\uff53\uff53\uff57\uff4f\uff52\uff44\uff11\uff12",
            "password12",
        ),  # full-width
        ("\ufb01ne print here", "fine print here"),  # the fi ligature
    ],
)
async def test_passwords_are_nfkc_normalised(work: PasswordWork, typed: str, stored: str) -> None:
    hashed = await work.hash(stored)
    assert await work.verify(hashed, typed)
    assert await work.verify(await work.hash(typed), stored)


def test_normalisation_is_nfkc() -> None:
    assert passwords.normalise_password("e\u0301") == "\u00e9"
    assert passwords.normalise_password("\u2460") == "1"


async def test_a_full_pool_refuses_instead_of_queueing_for_ever() -> None:
    work = PasswordWork(slots=1, wait_seconds=0.05)
    async with work.slot():
        started = time.monotonic()
        with pytest.raises(PasswordHashingBusyError):
            await work.hash("correct horse battery")
        assert time.monotonic() - started < 1
    # The slot is free again once its holder is done.
    assert await work.hash("correct horse battery")


async def test_at_most_slots_hashes_run_at_once() -> None:
    work = PasswordWork(slots=2, wait_seconds=5)
    running = peak = 0

    def busy() -> None:
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        time.sleep(0.05)
        running -= 1

    await asyncio.gather(*(work._run(busy) for _ in range(6)))
    assert peak <= 2


def test_pool_settings_are_checked() -> None:
    with pytest.raises(ValueError, match="slots"):
        PasswordWork(slots=0, wait_seconds=1)


def test_hashes_with_other_parameters_need_rehash() -> None:
    weaker = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1, type=Type.ID)
    assert passwords.needs_rehash(weaker.hash("correct horse battery"))
    assert not passwords.needs_rehash(passwords.HASHER.hash("correct horse battery"))
    assert passwords.needs_rehash("garbage")
